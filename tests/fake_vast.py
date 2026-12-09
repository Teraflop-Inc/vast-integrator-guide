"""An in-memory stand-in for the parts of the Vast REST API the package calls."""

from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from vast_integrator.client import TransportError, VastClient


@dataclass
class Clock:
    t: float = 1_000.0
    slept: list[float] = field(default_factory=list)

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s

    def monotonic(self) -> float:
        return self.t


class FakeVast:
    def __init__(self) -> None:
        self.offers: list[dict] = []
        self.instances: dict[int, dict] = {}
        self.next_id = 5000
        self.calls: list[tuple[str, str, dict, Any]] = []
        self.create_script: list[str] = []  # consumed one per create: ok, taken, unclear_created, ...
        self.status_script: dict[int, list[dict]] = {}  # per instance, one update applied per GET
        self.throttle = 0  # answer this many next requests with 429
        self.fail_5xx = 0  # answer this many next requests with 500
        self.deleted: list[int] = []
        self.delete_ignored: set[int] = set()  # DELETE says success but the instance stays
        self.page_size = 25
        self.pending: list[dict] = []  # instances from an unclear create that show up at the next create
        self.max_calls = 1000  # a client loop that never ends fails the test instead of hanging it

    def client(self, clock: Clock | None = None, **kw) -> VastClient:
        clock = clock or Clock()
        return VastClient(
            "test-key",
            tool_name="testtool/1",
            base_url="https://fake.vast",
            transport=self,
            sleep=clock.sleep,
            monotonic=clock.monotonic,
            **kw,
        )

    def add_instance(self, **fields) -> int:
        iid = fields.pop("id", None) or self._new_id()
        self.instances[iid] = {"id": iid, "actual_status": None, "intended_status": "running", **fields}
        return iid

    def _new_id(self) -> int:
        self.next_id += 1
        return self.next_id

    def __call__(self, method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> tuple[int, str]:
        assert headers["Authorization"] == "Bearer test-key"
        parsed = urllib.parse.urlparse(url)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        data = json.loads(body) if body else None
        self.calls.append((method, parsed.path, params, data))
        if len(self.calls) > self.max_calls:
            raise AssertionError(f"more than {self.max_calls} requests; is a loop stuck?")
        if self.throttle:
            self.throttle -= 1
            return 429, '{"detail": "slow down"}'
        if self.fail_5xx:
            self.fail_5xx -= 1
            return 500, "Internal Server Error"
        status, out = self._route(method, parsed.path, params, data)
        return status, json.dumps(out)

    def _route(self, method: str, path: str, params: dict, data: Any) -> tuple[int, Any]:
        parts = [p for p in path.split("/") if p]
        if method == "POST" and path == "/api/v0/bundles/":
            kind = data.get("type", "ondemand")
            offers = [o for o in self.offers if kind in o.get("kinds", ("ondemand", "bid"))]
            if kind == "bid":
                offers = [{**o, "dph_total": o["min_bid"] + o.get("storage_cost", 0.0)} for o in offers]
            cap = data.get("dph_total", {}).get("lte")
            if cap is not None:
                offers = [o for o in offers if o["dph_total"] <= cap]
            return 200, {"offers": offers[: data.get("limit", 64)]}
        if method == "PUT" and parts[:3] == ["api", "v0", "asks"]:
            return self._create(int(parts[3]), data)
        if method == "GET" and path == "/api/v1/instances/":
            return self._list(params)
        if parts[:3] == ["api", "v0", "instances"] and parts[3] == "bid_price":
            iid = int(parts[4])
            if iid not in self.instances:
                return 404, {"success": False, "error": "no_such_instance"}
            self.instances[iid]["bid"] = data["price"]
            return 200, {"success": True}
        if parts[:3] == ["api", "v0", "instances"] and len(parts) == 4:
            iid = int(parts[3])
            if method == "GET":
                inst = self.instances.get(iid)
                if inst is not None and self.status_script.get(iid):
                    inst.update(self.status_script[iid].pop(0))
                return 200, {"instances": dict(inst) if inst else None}
            if method == "DELETE":
                if iid not in self.instances:
                    return 404, {"success": False, "error": "no_such_instance", "msg": "Instance not found."}
                if iid not in self.delete_ignored:
                    del self.instances[iid]
                    self.deleted.append(iid)
                return 200, {"success": True}
        return 404, {"error": "no route", "path": path}

    def _create(self, offer_id: int, data: dict) -> tuple[int, Any]:
        for late in self.pending:
            self.instances[late["id"]] = late
        self.pending = []
        action = self.create_script.pop(0) if self.create_script else "ok"
        if action == "taken":
            return 410, {
                "success": False,
                "error": "no_such_ask",
                "msg": f"Instance type {offer_id} is no longer available.",
            }
        if action == "bad":
            return 400, {"success": False, "error": "invalid_args", "msg": "bad args"}
        iid = self._new_id()
        inst = {
            "id": iid,
            "label": data.get("label"),
            "actual_status": None,
            "intended_status": "running",
            "is_bid": "price" in data,
            "start_date": None,
            "create_body": data,
        }
        if action == "unclear_none":
            raise TransportError("read timed out", sent=True)
        if action == "unclear_late":
            self.pending.append(inst)
            raise TransportError("read timed out", sent=True)
        if action == "contract_but_failed":
            inst["intended_status"] = "stopped"
            self.instances[iid] = inst
            return 200, {"success": False, "new_contract": iid, "msg": "bid too low"}
        self.instances[iid] = inst
        if action == "unclear_created":
            raise TransportError("read timed out", sent=True)
        if action == "server_error_created":
            return 502, {"raw": "Bad Gateway"}
        return 200, {"success": True, "new_contract": iid}

    LIST_PARAMS = frozenset({"limit", "select_filters", "select_cols", "after_token"})

    def _list(self, params: dict) -> tuple[int, Any]:
        unknown = params.keys() - self.LIST_PARAMS
        if unknown:
            return 400, {"success": False, "error": "invalid_args", "msg": f"unknown parameters {sorted(unknown)}"}
        filters = json.loads(params.get("select_filters", "{}"))
        rows = sorted(self.instances.values(), key=lambda i: i["id"])
        for col, cond in filters.items():
            ((op, val),) = cond.items()
            if op == "like":
                return 400, {"success": False, "error": "invalid_args", "msg": "like is not a valid search op"}
            if op == "eq":
                rows = [r for r in rows if r.get(col) == val]
            elif op == "in":
                rows = [r for r in rows if r.get(col) in val]
        after = int(params.get("after_token", "0") or 0)
        rows = [r for r in rows if r["id"] > after]
        page = rows[: self.page_size]
        token = str(page[-1]["id"]) if len(rows) > self.page_size else None
        return 200, {"success": True, "instances": [dict(r) for r in page], "next_token": token}
