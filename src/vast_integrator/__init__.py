"""Reference code for tools that rent Vast.ai GPUs for their users.

One module per part of the docs page "Add Vast.ai to your orchestrator":

- ``client``: HTTP, auth, backoff, error parsing (section 9).
- ``offers``: good-host filters and correctly priced searches (sections 2 and 3).
- ``instances``: create, wait until ready, list, destroy (sections 1, 4, 5 and 6).
- ``cleanup``: labels, the orphan sweep, the on-box deadline (section 6).
- ``bids``: the bid ladder, outbid detection, changing a bid (section 7).
"""

from vast_integrator.bids import bid_ladder, bids_for_offer, change_bid
from vast_integrator.cleanup import (
    SweepResult,
    label_prefix,
    make_label,
    parse_label,
    self_destroy_line,
    sweep_orphans,
)
from vast_integrator.client import VastClient
from vast_integrator.errors import (
    DestroyNotConfirmed,
    InstanceFailed,
    OfferUnavailable,
    OutcomeUnknown,
    RateLimited,
    ReadyTimeout,
    TwoFactorRequired,
    VastError,
)
from vast_integrator.instances import (
    CreateSpec,
    ReadyInstance,
    Rental,
    create_first_available,
    create_instance,
    destroy_instance,
    find_by_label,
    find_by_prefix,
    get_instance,
    is_outbid,
    list_instances,
    wait_ready,
)
from vast_integrator.offers import HostFilters, Offer, job_cost, search_both, search_offers

__all__ = [
    "CreateSpec",
    "DestroyNotConfirmed",
    "HostFilters",
    "InstanceFailed",
    "Offer",
    "OfferUnavailable",
    "OutcomeUnknown",
    "RateLimited",
    "ReadyInstance",
    "ReadyTimeout",
    "Rental",
    "SweepResult",
    "TwoFactorRequired",
    "VastClient",
    "VastError",
    "bid_ladder",
    "bids_for_offer",
    "change_bid",
    "create_first_available",
    "create_instance",
    "destroy_instance",
    "find_by_label",
    "find_by_prefix",
    "get_instance",
    "is_outbid",
    "job_cost",
    "label_prefix",
    "list_instances",
    "make_label",
    "parse_label",
    "search_both",
    "search_offers",
    "self_destroy_line",
    "sweep_orphans",
    "wait_ready",
]
