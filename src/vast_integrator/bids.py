"""Interruptible instances: the bid ladder, outbid detection, changing a bid (page section 7).

The ladder and the outbid test come from vast-resume, which measured them on live rentals.
"""

from __future__ import annotations

from vast_integrator.client import VastClient
from vast_integrator.instances import is_outbid
from vast_integrator.offers import Offer

# min_bid is a floor, not the winning price. Measured 2026-11-09: bids at exactly min_bid won
# 2 of 20 rents; a 1.0x to 2.0x ladder won 12 of 20, at a median 7.5% over the floor.
LADDER = (1.0, 1.05, 1.1, 1.2, 1.35, 1.5, 1.75, 2.0)
MIN_PRICE = 0.001

__all__ = ["LADDER", "bid_ladder", "bids_for_offer", "change_bid", "is_outbid"]


def bid_ladder(min_bid: float, *, max_price: float | None = None) -> list[float]:
    """Bids to try on one offer, lowest first: ``min_bid`` times each ``LADDER`` step,
    never above ``max_price``. Each losing rung creates nothing when the create sends
    ``cancel_unavail: true``."""
    out: list[float] = []
    for m in LADDER:
        b = max(round(min_bid * m, 5), MIN_PRICE)
        if max_price is not None and b > max_price:
            break
        out.append(b)
    return out


def bids_for_offer(max_price: float | None = None):
    """A ``bids_for`` callback for ``instances.create_first_available``."""

    def bids_for(offer: Offer) -> list[float]:
        if offer.min_bid is None:
            return []
        return bid_ladder(offer.min_bid, max_price=max_price)

    return bids_for


def change_bid(client: VastClient, instance_id: int, price: float) -> None:
    """``PUT /api/v0/instances/bid_price/{id}/``. A paused instance whose new bid wins
    starts again on the same machine."""
    client.request(
        "PUT", f"/api/v0/instances/bid_price/{instance_id}/", json={"client_id": "me", "price": round(price, 5)}
    )
