"""Interruptible instances: choosing a bid, detecting an outbid, raising a bid
(page section 7).

WAITS ON CWORK-1343 (vast-resume): the bid strategy and the outbid watcher come from
that tool, so there is one implementation. Signatures only.
"""

from vast_integrator.client import VastClient
from vast_integrator.offers import Offer


def choose_bid(offer: Offer, *, max_price: float | None = None) -> float:
    """The bid for an interruptible offer. ``min_bid`` is the first to lose; the
    strategy above it comes from vast-resume and the CWORK-1277 measurements.
    Never above ``max_price``."""
    raise NotImplementedError


def is_outbid(instance: dict) -> bool:
    """True when the instance was stopped by a higher bid. dstack's test is
    ``cur_state == intended_status == next_state == "stopped"``; confirm against
    vast-resume's watcher before relying on it."""
    raise NotImplementedError


def change_bid(client: VastClient, instance_id: int, price: float) -> None:
    """``PUT /api/v0/instances/bid_price/{id}/``."""
    raise NotImplementedError
