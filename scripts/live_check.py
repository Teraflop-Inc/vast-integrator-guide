"""Exercise the package against the real Vast API. Rents cheap instances and destroys them.

    VAST_API_KEY=... uv run python scripts/live_check.py [--out runs/live.json]

Every instance is labeled ``vast-integrator-test:<run>``. On any error, every instance this
run created is destroyed before exiting. Expect a few cents of spend.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import timedelta

from vast_integrator import (
    CreateSpec,
    HostFilters,
    VastClient,
    bids_for_offer,
    change_bid,
    create_first_available,
    destroy_instance,
    find_by_label,
    find_by_prefix,
    get_instance,
    is_outbid,
    label_prefix,
    make_label,
    search_offers,
    sweep_orphans,
    wait_ready,
)

TOOL = "vast-integrator-test"
KEEP = (
    "id label actual_status intended_status cur_state next_state status_msg is_bid min_bid dph_base dph_total "
    "gpu_name num_gpus machine_id geolocation start_date public_ipaddr ports image_runtype"
).split()
created: dict[int, dict] = {}
events: list[dict] = []


def log(msg: str, **data) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)
    events.append({"t": round(time.time(), 1), "msg": msg, **data})


def slim(inst: dict | None) -> dict | None:
    return None if inst is None else {k: inst.get(k) for k in KEEP}


def rent(client, offers, spec, **kw):
    r = create_first_available(client, offers, spec, on_event=lambda m: log(m), **kw)
    created[r.instance_id] = {"label": r.label, "t_create": time.time(), "offer_dph": r.offer.price_per_hour}
    log(
        f"rented {r.instance_id} ({r.offer.gpu_name}, {r.offer.geolocation}) offer {r.offer.id} "
        f"${r.offer.price_per_hour:.4f}/h bid={r.bid} label={r.label} adopted={r.adopted}",
        instance=r.instance_id,
        offer=r.offer.raw.get("id"),
        bid=r.bid,
    )
    return r


def gone(client, iid: int, why: str) -> None:
    info = created.get(iid, {})
    info["t_gone"] = time.time()
    log(f"{iid} gone: {why}", instance=iid)


def http_ok(ready) -> bool:
    url = f"http://{ready.public_ip}:{ready.ports[8080]}/"
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status == 200
    except OSError:
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=f"runs/live-{time.strftime('%Y-%m-%d')}.json")
    ap.add_argument("--max-price", type=float, default=0.12)
    a = ap.parse_args()
    client = VastClient(os.environ["VAST_API_KEY"], tool_name="vast-integrator-live-check/0.1")
    run = time.strftime("live-%H%M%S")
    prefix = label_prefix(TOOL)
    result: dict = {"run": run, "checks": {}}
    checks = result["checks"]

    before = find_by_prefix(client, prefix)
    assert not before, f"test instances already exist: {[i['id'] for i in before]}"
    credit0 = client.request("GET", "/api/v0/users/current/").get("credit")

    try:
        filters = HostFilters()
        od = search_offers(client, filters, disk_gb=10, max_price=a.max_price, limit=50)
        log(f"on-demand search: {len(od)} offers, cheapest ${od[0].price_per_hour:.4f}/h" if od else "no offers")
        checks["search_ondemand_count"] = len(od)
        assert od and all(x.price_per_hour <= a.max_price for x in od)
        assert [x.price_per_hour for x in od] == sorted(x.price_per_hour for x in od)

        # A: a web server, ready means our HTTP check passes. B: a sleeper for the janitor.
        web = CreateSpec(
            image="python:3.12-slim",
            label=make_label(TOOL, run + "-web"),
            disk_gb=10,
            command="python3 -m http.server 8080",
            ports=(8080,),
            max_runtime_s=3600,
        )
        sleeper = CreateSpec(
            image="python:3.12-slim",
            label=make_label(TOOL, run + "-orphan"),
            disk_gb=10,
            command="sleep infinity",
            max_runtime_s=3600,
        )
        deadline = CreateSpec(
            image="python:3.12-slim",
            label=make_label(TOOL, run + "-deadline"),
            disk_gb=10,
            command="sleep infinity",
            max_runtime_s=90,
        )
        ra = rent(client, od, web)
        rb = rent(client, [o for o in od if o.machine_id != ra.offer.machine_id], sleeper)
        rc = rent(client, [o for o in od if o.machine_id not in (ra.offer.machine_id, rb.offer.machine_id)], deadline)

        t0 = time.time()
        seen: list[str] = []
        ready = wait_ready(
            client,
            ra.instance_id,
            ports=(8080,),
            deadline_s=900,
            check=http_ok,
            on_status=lambda i: (
                seen.append(i.get("actual_status") or "")
                if not seen or seen[-1] != (i.get("actual_status") or "")
                else None
            ),
        )
        log(f"A ready in {time.time() - t0:.0f}s at {ready.public_ip}:{ready.ports[8080]}; statuses {seen}")
        inst_a = get_instance(client, ra.instance_id)
        checks["ready_a"] = {"seconds": round(time.time() - t0), "statuses": seen, "instance": slim(inst_a)}
        assert inst_a["label"] == ra.label

        listed = {i["id"] for i in find_by_prefix(client, prefix)}
        log(f"find_by_prefix: {sorted(listed)}")
        assert {ra.instance_id, rb.instance_id} <= listed
        assert [i["id"] for i in find_by_label(client, ra.label)] == [ra.instance_id]

        # Which labels Vast accepts: relabel A, read it back, then restore.
        probes = {"long_100": "vast-integrator-test:" + "x" * 79, "chars": "vast-integrator-test:a/b@c+d=e.f_g h"}
        checks["label_probe"] = {}
        for name, lab in probes.items():
            st, body = client.send("PUT", f"/api/v0/instances/{ra.instance_id}/", json={"label": lab})
            back = get_instance(client, ra.instance_id)["label"]
            checks["label_probe"][name] = {"sent_len": len(lab), "status": st, "body": body, "read_back": back}
            log(f"label probe {name}: HTTP {st}, read back {len(back or '')} chars, equal={back == lab}")
        client.request("PUT", f"/api/v0/instances/{ra.instance_id}/", json={"label": ra.label})

        # Janitor: B is unknown and old enough (grace 0); A is known and must survive.
        wait_ready(client, rb.instance_id, deadline_s=900)
        dry = sweep_orphans(
            client, prefix=prefix, known_ids={ra.instance_id, rc.instance_id}, grace=timedelta(0), dry_run=True
        )
        sw = sweep_orphans(client, prefix=prefix, known_ids={ra.instance_id, rc.instance_id}, grace=timedelta(0))
        log(f"janitor dry run {dry}; real {sw}")
        checks["janitor"] = {"dry": dry.__dict__, "real": sw.__dict__}
        assert sw.destroyed == [rb.instance_id] and ra.instance_id in sw.skipped_known and not sw.failed
        gone(client, rb.instance_id, "janitor")
        assert get_instance(client, ra.instance_id) is not None, "the known instance survived the sweep"

        # On-box deadline: C destroys itself 90 s after its command starts (python3 fallback, no curl).
        t_run = None
        tc = time.time()
        while time.time() - tc < 900:
            inst_c = get_instance(client, rc.instance_id)
            if inst_c is None:
                break
            if inst_c.get("actual_status") == "running" and t_run is None:
                t_run = time.time()
                log(f"C running after {t_run - tc:.0f}s; waiting for it to destroy itself")
            time.sleep(5)
        checks["self_destroy"] = {
            "gone": inst_c is None,
            "seconds_after_running": None if t_run is None else round(time.time() - t_run),
        }
        log(f"C self-destroy: {checks['self_destroy']}")
        assert inst_c is None and t_run is not None
        gone(client, rc.instance_id, "self-destroy")

        # Destroy A, then destroy it again: the second call must also succeed.
        destroy_instance(client, ra.instance_id)
        gone(client, ra.instance_id, "destroy_instance")
        st, body = client.send("DELETE", f"/api/v0/instances/{ra.instance_id}/")
        checks["delete_again"] = {"status": st, "body": body}
        log(f"second DELETE on a destroyed instance: HTTP {st} {body}")
        destroy_instance(client, ra.instance_id)
        st, body = client.send("GET", f"/api/v0/instances/{ra.instance_id}/")
        checks["get_destroyed"] = {"status": st, "body": body}

        # Interruptible: bid search, ladder create, read what Vast reports, change the bid.
        bid_offers = search_offers(client, filters, disk_gb=10, kind="bid", max_price=a.max_price, limit=50)
        log(f"bid search: {len(bid_offers)} offers, cheapest ${bid_offers[0].price_per_hour:.4f}/h")
        checks["search_bid_count"] = len(bid_offers)
        bid_spec = CreateSpec(
            image="python:3.12-slim",
            label=make_label(TOOL, run + "-bid"),
            disk_gb=10,
            command="sleep infinity",
            max_runtime_s=3600,
        )
        rd = rent(client, bid_offers, bid_spec, bids_for=bids_for_offer(a.max_price), max_offers=10)
        t0 = time.time()
        try:
            wait_ready(client, rd.instance_id, deadline_s=900)
            inst_d = get_instance(client, rd.instance_id)
            log(f"D running in {time.time() - t0:.0f}s: {slim(inst_d)}")
            checks["bid"] = {
                "bid": rd.bid,
                "offer_min_bid": rd.offer.min_bid,
                "offer_dph": rd.offer.price_per_hour,
                "instance": slim(inst_d),
                "outbid": False,
            }
            new_bid = round(rd.bid * 1.1, 5)
            change_bid(client, rd.instance_id, new_bid)
            time.sleep(10)
            inst_d2 = get_instance(client, rd.instance_id)
            checks["bid"]["after_change"] = {"new_bid": new_bid, "instance": slim(inst_d2)}
            log(
                f"after change_bid({new_bid}): dph_base={inst_d2.get('dph_base')} "
                f"dph_total={inst_d2.get('dph_total')} outbid={is_outbid(inst_d2)}"
            )
        except Exception as exc:
            checks["bid"] = {"bid": rd.bid, "error": repr(exc)}
            log(f"D did not run: {exc!r}")
        if get_instance(client, rd.instance_id) is not None:
            destroy_instance(client, rd.instance_id)
        gone(client, rd.instance_id, "destroy_instance")
    finally:
        for iid in list(created):
            try:
                if get_instance(client, iid) is not None:
                    destroy_instance(client, iid)
                    created[iid].setdefault("t_gone", time.time())
                    log(f"cleanup destroyed {iid}")
            except Exception as exc:
                log(f"CLEANUP FAILED for {iid}: {exc!r}")
        left = find_by_prefix(client, prefix)
        result["left_after"] = [i["id"] for i in left]
        log(f"test instances left: {len(left)}")
        cost = 0.0
        for info in created.values():
            hours = (info.get("t_gone", time.time()) - info["t_create"]) / 3600
            info["est_cost"] = round(hours * info["offer_dph"], 5)
            cost += info["est_cost"]
        credit1 = client.request("GET", "/api/v0/users/current/").get("credit")
        result.update(
            created={str(k): v for k, v in created.items()},
            est_cost=round(cost, 4),
            credit_delta=None if credit0 is None or credit1 is None else round(credit0 - credit1, 4),
            events=events,
        )
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w") as f:
            json.dump(result, f, indent=1, default=str)
        log(f"estimated cost ${cost:.4f}; credit change ${result['credit_delta']}; wrote {a.out}")
    return 0 if not result["left_after"] else 1


if __name__ == "__main__":
    sys.exit(main())
