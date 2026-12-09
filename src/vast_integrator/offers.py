"""Good-host filters and correctly priced offer searches (page sections 2 and 3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from vast_integrator.client import VastClient

OfferKind = Literal["ondemand", "bid"]


@dataclass(frozen=True)
class HostFilters:
    """Filters every unattended search should send. Defaults follow the page's section 2.

    Every field is user-overridable; ``None`` drops the filter. ``extra`` is merged last,
    in the search API's own format, for anything not covered here.
    """

    min_reliability: float | None = 0.98
    min_direct_ports: int | None = 1
    min_inet_down_mbps: float | None = 500
    min_cuda: float | None = 12.8
    verified_only: bool = True
    datacenter_only: bool = False
    gpu_names: tuple[str, ...] = ()
    num_gpus: int = 1
    min_gpu_ram_gb: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_query(self, *, disk_gb: int | None = None) -> dict:
        """The filter part of a ``POST /api/v0/bundles/`` body.

        Always adds ``rentable: true`` and ``rented: false``. Uses ``reliability2``.
        Converts ``min_gpu_ram_gb`` to MB, the unit of the REST API (the CLI takes GB).
        """
        q: dict[str, Any] = {
            "rentable": {"eq": True},
            "rented": {"eq": False},
            "num_gpus": {"eq": self.num_gpus},
        }
        if self.verified_only:
            q["verified"] = {"eq": True}
        if self.datacenter_only:
            q["datacenter"] = {"eq": True}
        if self.min_reliability is not None:
            q["reliability2"] = {"gte": self.min_reliability}
        if self.min_direct_ports is not None:
            q["direct_port_count"] = {"gte": self.min_direct_ports}
        if self.min_inet_down_mbps is not None:
            q["inet_down"] = {"gte": self.min_inet_down_mbps}
        if self.min_cuda is not None:
            q["cuda_max_good"] = {"gte": self.min_cuda}
        if self.gpu_names:
            q["gpu_name"] = {"in": list(self.gpu_names)}
        if self.min_gpu_ram_gb is not None:
            q["gpu_ram"] = {"gte": round(self.min_gpu_ram_gb * 1024)}
        if disk_gb is not None:
            q["disk_space"] = {"gte": disk_gb}
        q.update(self.extra)
        return q


@dataclass(frozen=True)
class Offer:
    """One search result, with the fields a tool ranks and creates on."""

    id: int
    kind: OfferKind
    gpu_name: str
    num_gpus: int
    price_per_hour: float  # dph_total: with the searched disk; for "bid", the minimum bid plus storage
    min_bid: float | None
    reliability: float
    inet_down_mbps: float
    inet_down_cost_per_gb: float
    inet_up_cost_per_gb: float
    machine_id: int
    host_id: int
    geolocation: str
    raw: dict

    @classmethod
    def from_raw(cls, o: dict, kind: OfferKind) -> Offer:
        return cls(
            id=int(o["id"]),
            kind=kind,
            gpu_name=str(o.get("gpu_name") or ""),
            num_gpus=int(o.get("num_gpus") or 0),
            price_per_hour=float(o["dph_total"]),
            min_bid=None if o.get("min_bid") is None else float(o["min_bid"]),
            reliability=float(o.get("reliability2") or o.get("reliability") or 0.0),
            inet_down_mbps=float(o.get("inet_down") or 0.0),
            inet_down_cost_per_gb=float(o.get("inet_down_cost") or 0.0),
            inet_up_cost_per_gb=float(o.get("inet_up_cost") or 0.0),
            machine_id=int(o.get("machine_id") or 0),
            host_id=int(o.get("host_id") or 0),
            geolocation=str(o.get("geolocation") or ""),
            raw=o,
        )


def search_offers(
    client: VastClient,
    filters: HostFilters,
    *,
    disk_gb: int,
    kind: OfferKind = "ondemand",
    max_price: float | None = None,
    limit: int = 200,
) -> list[Offer]:
    """Search offers, cheapest first.

    Sends ``allocated_storage=disk_gb`` so ``dph_total`` includes the real disk (the
    default is 8 GB), ``order=[["dph_total", "asc"]]`` (the default order is Vast's
    score), and an explicit ``limit`` (the default is 64).

    With ``kind="bid"`` the server prices each offer at its minimum bid, so
    ``max_price`` caps the interruptible price. With the default search, a cap would
    hide machines whose on-demand price is above it (dstack issue #4516).
    """
    body = {
        **filters.to_query(disk_gb=disk_gb),
        "type": kind,
        "allocated_storage": disk_gb,
        "order": [["dph_total", "asc"]],
        "limit": limit,
    }
    if max_price is not None:
        body["dph_total"] = {"lte": max_price}
    data = client.request("POST", "/api/v0/bundles/", json=body)
    offers = [Offer.from_raw(o, kind) for o in data.get("offers") or []]
    # Sort again on our side: ranking must not depend on the server honoring "order".
    return sorted(offers, key=lambda o: o.price_per_hour)


def search_both(
    client: VastClient,
    filters: HostFilters,
    *,
    disk_gb: int,
    max_price: float | None = None,
    limit: int = 200,
) -> list[Offer]:
    """On-demand and interruptible offers in one list, cheapest first: two searches,
    merged. For a user who accepts either. The same machine can appear twice, once per kind."""
    both = search_offers(client, filters, disk_gb=disk_gb, kind="ondemand", max_price=max_price, limit=limit)
    both += search_offers(client, filters, disk_gb=disk_gb, kind="bid", max_price=max_price, limit=limit)
    return sorted(both, key=lambda o: o.price_per_hour)


def job_cost(offer: Offer, *, hours: float, gb_in: float = 0.0, gb_out: float = 0.0) -> float:
    """Estimated dollars for a whole job: hours times the hourly price, plus bandwidth
    in and out at the host's per-GB prices. Bandwidth can outweigh the GPU on
    data-heavy jobs, so rank on this, not on the hourly price alone."""
    return hours * offer.price_per_hour + gb_in * offer.inet_down_cost_per_gb + gb_out * offer.inet_up_cost_per_gb
