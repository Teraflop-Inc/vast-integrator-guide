import subprocess
from datetime import timedelta

import pytest
from fake_vast import FakeVast

from vast_integrator.bids import bid_ladder, change_bid
from vast_integrator.cleanup import label_prefix, make_label, parse_label, self_destroy_line, sweep_orphans
from vast_integrator.instances import is_outbid

NOW = 2_000_000.0


def test_labels():
    assert make_label("mytool", "run-42") == "mytool:run-42"
    assert make_label("mytool", "run-42", 3) == "mytool:run-42:a3"
    assert parse_label("mytool:run-42:a3", "mytool") == ("run-42", 3)
    assert parse_label("mytool:run-42", "mytool") == ("run-42", None)
    assert parse_label("other:run-42", "mytool") is None
    assert label_prefix("gha") == "gha:"


@pytest.mark.parametrize("bad", ["", "a:a1", "has space"])
def test_run_ids_cannot_contain_the_separator(bad):
    with pytest.raises(ValueError):
        make_label("mytool", bad)


def test_label_length_is_capped():
    with pytest.raises(ValueError):
        make_label("mytool", "x" * 60)


def test_sweep_destroys_old_unknown_instances_including_stopped():
    fake = FakeVast()
    old = fake.add_instance(label="t:a", start_date=NOW - 3600)
    paused = fake.add_instance(label="t:b", start_date=NOW - 3600, actual_status="stopped", intended_status="stopped")
    known = fake.add_instance(label="t:c", start_date=NOW - 3600)
    young = fake.add_instance(label="t:d", start_date=NOW - 60)
    unstarted = fake.add_instance(label="t:e", start_date=None)
    other = fake.add_instance(label="someone-else", start_date=NOW - 99999)
    r = sweep_orphans(fake.client(), prefix="t:", known_ids={known}, grace=timedelta(minutes=15), now=lambda: NOW)
    assert sorted(r.destroyed) == sorted([old, paused])
    assert r.skipped_known == [known] and r.skipped_young == [young] and r.skipped_unstarted == [unstarted]
    assert other in fake.instances, "never touches labels outside the prefix"


def test_sweep_asks_about_unstarted_instances_and_dry_run_destroys_nothing():
    fake = FakeVast()
    done = fake.add_instance(label="t:finished", start_date=None)
    live = fake.add_instance(label="t:running", start_date=None)
    finished = {"t:finished": True, "t:running": None}
    r = sweep_orphans(fake.client(), prefix="t:", run_finished=finished.get, dry_run=True, now=lambda: NOW)
    assert r.destroyed == [done] and r.skipped_unstarted == [live] and fake.deleted == []


@pytest.mark.parametrize("bad", ["t", "", "t:x"])
def test_sweep_prefix_must_end_with_the_separator(bad):
    fake = FakeVast()
    fake.add_instance(label="t-other:a", start_date=NOW - 3600)
    with pytest.raises(ValueError):
        sweep_orphans(fake.client(), prefix=bad, now=lambda: NOW)
    assert fake.deleted == []


def test_sweep_records_failures_and_goes_on():
    fake = FakeVast()
    a = fake.add_instance(label="t:a", start_date=NOW - 3600)
    b = fake.add_instance(label="t:b", start_date=NOW - 3600)
    fake.delete_ignored.add(a)
    c = fake.client()
    r = sweep_orphans(c, prefix="t:", now=lambda: NOW)
    assert r.destroyed == [b] and list(r.failed) == [a]


def test_bid_ladder():
    assert bid_ladder(0.1) == [0.1, 0.105, 0.11, 0.12, 0.135, 0.15, 0.175, 0.2]
    assert bid_ladder(0.1, max_price=0.12) == [0.1, 0.105, 0.11, 0.12]
    assert bid_ladder(0.0) == [0.001] * 8
    assert bid_ladder(0.5, max_price=0.4) == []


def test_is_outbid():
    assert is_outbid({"is_bid": True, "intended_status": "stopped", "actual_status": "running"})
    assert not is_outbid({"is_bid": False, "intended_status": "stopped"}), "on-demand stops are not outbids"
    assert not is_outbid({"is_bid": True, "intended_status": "running", "actual_status": "running"})


def test_change_bid():
    fake = FakeVast()
    iid = fake.add_instance(label="t:a", is_bid=True)
    change_bid(fake.client(), iid, 0.1234567)
    assert fake.calls[-1][3] == {"client_id": "me", "price": 0.12346}


def test_self_destroy_line_is_valid_sh_and_keeps_the_key_off_argv():
    line = self_destroy_line(14400)
    subprocess.run(["sh", "-n", "-c", line], check=True)
    assert line.startswith("(sleep 14400;") and line.endswith("&")
    assert "-H @-" in line, "curl reads the key from stdin, not argv"
    with pytest.raises(ValueError):
        self_destroy_line(0)
