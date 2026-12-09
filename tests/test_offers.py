from fake_vast import FakeVast

from vast_integrator.offers import HostFilters, job_cost, search_both, search_offers


def offer(id, dph, min_bid, **kw):
    return {
        "id": id,
        "dph_total": dph,
        "min_bid": min_bid,
        "gpu_name": "RTX 3090",
        "num_gpus": 1,
        "reliability2": 0.99,
        "inet_down": 900,
        "inet_down_cost": 0.01,
        "inet_up_cost": 0.02,
        "machine_id": id * 10,
        "host_id": 1,
        "geolocation": "Quebec, CA",
        **kw,
    }


def test_default_filters_match_the_page():
    q = HostFilters().to_query(disk_gb=40)
    assert q == {
        "rentable": {"eq": True},
        "rented": {"eq": False},
        "num_gpus": {"eq": 1},
        "verified": {"eq": True},
        "reliability2": {"gte": 0.98},
        "direct_port_count": {"gte": 1},
        "inet_down": {"gte": 500},
        "cuda_max_good": {"gte": 12.8},
        "disk_space": {"gte": 40},
    }


def test_filters_are_overridable_and_gpu_ram_is_sent_in_mb():
    q = HostFilters(
        min_cuda=None, gpu_names=("RTX 4090",), min_gpu_ram_gb=24, extra={"geolocation": {"neq": "CN"}}
    ).to_query()
    assert "cuda_max_good" not in q, "None drops a filter"
    assert q["gpu_ram"] == {"gte": 24576}, "REST takes MB"
    assert q["gpu_name"] == {"in": ["RTX 4090"]} and q["geolocation"] == {"neq": "CN"}


def test_search_sends_storage_order_limit_and_type():
    fake = FakeVast()
    fake.offers = [offer(1, 0.5, 0.2), offer(2, 0.3, 0.25)]
    got = search_offers(fake.client(), HostFilters(), disk_gb=120, max_price=0.4)
    body = fake.calls[0][3]
    assert body["allocated_storage"] == 120 and body["order"] == [["dph_total", "asc"]] and body["limit"] == 200
    assert body["type"] == "ondemand" and body["dph_total"] == {"lte": 0.4}
    assert [o.id for o in got] == [2], "the cap applies to the on-demand price"


def test_bid_search_finds_cheap_interruptibles_the_ondemand_cap_hides():
    fake = FakeVast()
    fake.offers = [offer(1, 0.869, 0.202, storage_cost=0.002)]
    c = fake.client()
    assert search_offers(c, HostFilters(), disk_gb=10, max_price=0.3) == [], "dstack #4516: hidden by the cap"
    bid = search_offers(c, HostFilters(), disk_gb=10, kind="bid", max_price=0.3)
    assert [(o.id, o.kind, round(o.price_per_hour, 3)) for o in bid] == [(1, "bid", 0.204)]


def test_search_both_merges_cheapest_first():
    fake = FakeVast()
    fake.offers = [offer(1, 0.5, 0.1), offer(2, 0.4, 0.35, kinds=("ondemand",))]
    got = search_both(fake.client(), HostFilters(), disk_gb=10)
    assert [(o.id, o.kind) for o in got] == [(1, "bid"), (2, "ondemand"), (1, "ondemand")]


def test_job_cost_counts_bandwidth():
    fake = FakeVast()
    fake.offers = [offer(1, 0.5, 0.1)]
    (o,) = search_offers(fake.client(), HostFilters(), disk_gb=10)
    assert job_cost(o, hours=2, gb_in=100, gb_out=50) == 2 * 0.5 + 100 * 0.01 + 50 * 0.02
