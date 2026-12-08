"""Good-host filters and correctly priced offer searches (page sections 2 and 3)."""

from dataclasses import dataclass
from typing import Literal

from vast_integrator.client import VastClient

OfferKind = Literal["ondemand", "bid"]


@dataclass(frozen=True)
class HostFilters:
    """Filters every unattended search should send. Defaults follow OUTLINE.md section 2.

    Every field is user-overridable; ``None`` drops the filter.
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

    def to_query(self) -> dict:
        """The filter part of a ``POST /api/v0/bundles/`` body.

        Always adds ``rentable: true`` and ``rented: false``. Uses ``reliability2``.
        Converts ``min_gpu_ram_gb`` to MB, the unit of the REST API.
        """
        raise NotImplementedError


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
    raise NotImplementedError


def search_both(
    client: VastClient,
    filters: HostFilters,
    *,
    disk_gb: int,
    max_price: float | None = None,
    limit: int = 200,
) -> list[Offer]:
    """On-demand and interruptible offers in one list, cheapest first: two searches,
    merged. For a user who accepts either."""
    raise NotImplementedError


def job_cost(offer: Offer, *, hours: float, gb_in: float = 0.0, gb_out: float = 0.0) -> float:
    """Estimated dollars for a whole job: hours times the hourly price, plus bandwidth
    in and out at the host's per-GB prices. Bandwidth can outweigh the GPU on
    data-heavy jobs, so rank on this, not on the hourly price alone."""
    raise NotImplementedError
