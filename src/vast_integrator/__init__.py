"""Reference code for tools that rent Vast.ai GPUs for their users.

One module per section of the docs page (see OUTLINE.md):

- ``client``: HTTP, auth, 429 backoff, error parsing (page section 9).
- ``offers``: good-host filters and correctly priced searches (sections 2 and 3).
- ``instances``: create, wait until ready, destroy (sections 1, 4 and 5).
- ``cleanup``: labels, listing, the orphan sweep, the on-box deadline (section 6).
- ``bids``: interruptible bids and outbid detection (section 7, waits on CWORK-1343).

Skeleton only: every function raises ``NotImplementedError``. Bodies come from the
CWORK-1342 runner and CWORK-1343 vast-resume code, so there is one implementation.
"""

from vast_integrator.errors import (
    InstanceFailed,
    RateLimited,
    ReadyTimeout,
    TwoFactorRequired,
    VastError,
)

__all__ = [
    "InstanceFailed",
    "RateLimited",
    "ReadyTimeout",
    "TwoFactorRequired",
    "VastError",
]
