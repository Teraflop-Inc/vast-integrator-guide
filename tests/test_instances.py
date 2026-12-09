import pytest
from fake_vast import Clock, FakeVast
from test_offers import offer

from vast_integrator.bids import bids_for_offer
from vast_integrator.errors import (
    DestroyNotConfirmed,
    InstanceFailed,
    OfferUnavailable,
    ReadyTimeout,
    VastError,
)
from vast_integrator.instances import (
    CreateSpec,
    create_first_available,
    create_instance,
    destroy_instance,
    find_by_label,
    find_by_prefix,
    list_instances,
    wait_ready,
)
from vast_integrator.offers import Offer

SPEC = CreateSpec(image="python:3.12-slim", label="testtool:run1", disk_gb=10, command="python -m http.server 8080")


def offers(*specs) -> list[Offer]:
    return [Offer.from_raw(offer(i, 0.3, 0.1), kind) for i, kind in specs]


def test_create_body():
    fake = FakeVast()
    spec = CreateSpec(
        image="img", label="t:r", disk_gb=20, command="run", ports=(8080,), env={"A": "1"}, max_runtime_s=60
    )
    iid = create_instance(fake.client(), offers((1, "ondemand"))[0], spec)
    body = fake.instances[iid]["create_body"]
    assert (
        body["args"][:2] == ["sh", "-c"]
        and body["args"][2].startswith("(sleep 60;")
        and body["args"][2].endswith("\nrun")
    )
    assert body["env"] == {"A": "1", "__SOURCE": "testtool/1", "-p 8080:8080": "1"}
    assert body["cancel_unavail"] is True and body["label"] == "t:r" and "price" not in body


def test_ssh_runtype_uses_onstart_and_checks_its_length():
    body = CreateSpec(image="i", label="t:r", disk_gb=1, command="echo hi", runtype="ssh").to_body(
        label="t:r", bid=0.123456, tool_tag="x"
    )
    assert body["onstart"] == "echo hi" and "args" not in body and body["price"] == 0.12346
    with pytest.raises(ValueError):
        CreateSpec(image="i", label="t:r", disk_gb=1, command="x" * 5000, runtype="ssh").to_body(
            label="t:r", bid=None, tool_tag="x"
        )


def test_failed_create_with_contract_destroys_that_instance():
    fake = FakeVast()
    fake.create_script = ["contract_but_failed"]
    with pytest.raises(VastError):
        create_instance(fake.client(), offers((1, "bid"))[0], SPEC, bid=0.1)
    assert fake.instances == {} and len(fake.deleted) == 1, "the stopped leftover was destroyed"


def test_taken_offer_raises_offer_unavailable():
    fake = FakeVast()
    fake.create_script = ["taken"]
    with pytest.raises(OfferUnavailable):
        create_instance(fake.client(), offers((1, "ondemand"))[0], SPEC)


def test_first_available_walks_offers_and_bid_ladder():
    fake = FakeVast()
    fake.create_script = ["taken", "taken", "taken", "ok"]
    r = create_first_available(fake.client(), offers((1, "ondemand"), (2, "bid")), SPEC, bids_for=bids_for_offer(0.2))
    creates = [c for c in fake.calls if c[0] == "PUT"]
    assert [c[1] for c in creates] == ["/api/v0/asks/1/", "/api/v0/asks/2/", "/api/v0/asks/2/", "/api/v0/asks/2/"]
    assert [c[3].get("price") for c in creates] == [None, 0.1, 0.105, 0.11], "ladder 1.0x, 1.05x, 1.1x"
    assert r.offer.id == 2 and r.bid == 0.11 and r.label == "testtool:run1:a1" and not r.adopted


def test_bid_offer_without_bids_for_raises_instead_of_renting_on_demand():
    fake = FakeVast()
    with pytest.raises(ValueError, match="bids_for"):
        create_first_available(fake.client(), offers((1, "bid")), SPEC)
    assert not [c for c in fake.calls if c[0] == "PUT"], "nothing was created"


def test_unclear_create_is_adopted_by_label_not_resent():
    fake = FakeVast()
    fake.create_script = ["unclear_created"]
    r = create_first_available(fake.client(), offers((1, "ondemand"), (2, "ondemand")), SPEC)
    assert r.adopted and r.instance_id in fake.instances
    assert sum(1 for c in fake.calls if c[0] == "PUT") == 1, "the create was not sent twice"


def test_unclear_create_with_nothing_found_moves_to_a_new_attempt_label():
    fake = FakeVast()
    fake.create_script = ["unclear_none", "ok"]
    r = create_first_available(fake.client(), offers((1, "ondemand"), (2, "ondemand")), SPEC, adopt_wait_s=10)
    assert r.offer.id == 2 and r.label == "testtool:run1:a2"


def test_late_instance_from_an_older_attempt_is_destroyed_not_adopted():
    fake = FakeVast()
    fake.create_script = ["unclear_late", "unclear_created"]
    r = create_first_available(fake.client(), offers((1, "ondemand"), (2, "ondemand")), SPEC, adopt_wait_s=0)
    assert r.label == "testtool:run1:a2" and r.adopted
    assert [i["label"] for i in fake.instances.values()] == ["testtool:run1:a2"], "the late a1 instance was destroyed"
    assert len(fake.deleted) == 1


def test_wait_ready_needs_running_ip_and_ports_then_check():
    fake, clock = FakeVast(), Clock()
    iid = fake.add_instance(label="t:r")
    fake.status_script[iid] = [
        {"actual_status": "loading"},
        {"actual_status": "running", "public_ipaddr": "1.2.3.4\n", "ports": {}},
        {"ports": {"8080/tcp": [{"HostIp": "0.0.0.0", "HostPort": "41234"}]}},
        {},
    ]
    checks = []
    r = wait_ready(fake.client(clock), iid, ports=(8080,), check=lambda x: checks.append(x) or len(checks) > 1)
    assert r.public_ip == "1.2.3.4" and r.ports == {8080: 41234}
    assert len(checks) == 2, "check runs only once ports are mapped, and until it passes"


def test_wait_ready_waits_for_the_ports_without_a_check():
    fake = FakeVast()
    iid = fake.add_instance(label="t:r")
    fake.status_script[iid] = [
        {"actual_status": "running", "public_ipaddr": "1.2.3.4", "ports": {}},
        {"ports": {"8080/tcp": [{"HostIp": "0.0.0.0", "HostPort": "41234"}]}},
    ]
    r = wait_ready(fake.client(), iid, ports=(8080,))
    assert r.ports == {8080: 41234}, "not ready until the wanted port is mapped"


@pytest.mark.parametrize(
    "update",
    [
        {"actual_status": "exited"},
        {"actual_status": "offline"},
        {"actual_status": "unknown"},
        {"actual_status": "created", "status_msg": "Error: OCI runtime create failed: no GPU"},
        {"actual_status": "running", "intended_status": "stopped", "is_bid": True},
    ],
)
def test_wait_ready_fails_fast_and_destroys(update):
    fake = FakeVast()
    iid = fake.add_instance(label="t:r")
    fake.status_script[iid] = [{"actual_status": "loading"}, update]
    with pytest.raises(InstanceFailed):
        wait_ready(fake.client(), iid)
    assert iid in fake.deleted


def test_wait_ready_times_out_and_destroys():
    fake, clock = FakeVast(), Clock()
    iid = fake.add_instance(label="t:r", actual_status="loading")
    with pytest.raises(ReadyTimeout):
        wait_ready(fake.client(clock), iid, deadline_s=60, poll_s=10)
    assert iid in fake.deleted and 55 <= sum(clock.slept) <= 70


def test_wait_ready_gone_instance():
    fake = FakeVast()
    with pytest.raises(InstanceFailed, match="gone"):
        wait_ready(fake.client(), 999)


def test_destroy_is_idempotent_and_confirmed_by_listing():
    fake = FakeVast()
    iid = fake.add_instance(label="t:r")
    c = fake.client()
    destroy_instance(c, iid)
    destroy_instance(c, iid)
    assert fake.deleted == [iid]
    lists = [c for c in fake.calls if c[1] == "/api/v1/instances/"]
    assert '"id": {"eq": ' in lists[0][2]["select_filters"]


def test_destroy_not_confirmed():
    fake, clock = FakeVast(), Clock()
    iid = fake.add_instance(label="t:r")
    fake.delete_ignored.add(iid)
    with pytest.raises(DestroyNotConfirmed):
        destroy_instance(fake.client(clock), iid, confirm_s=10)


def test_list_paginates_and_prefix_filters_client_side():
    fake = FakeVast()
    for n in range(60):
        fake.add_instance(label=f"testtool:r{n}" if n % 2 else f"other:r{n}")
    fake.add_instance(label="other:testtool:r99")
    c = fake.client()
    assert len(list(list_instances(c))) == 61
    assert len([x for x in fake.calls if x[1] == "/api/v1/instances/"]) == 3, "pages of 25"
    assert len(find_by_prefix(c, "testtool:")) == 30, "the prefix must be at the start of the label"
    assert [i["label"] for i in find_by_label(c, "other:r4")] == ["other:r4"]
