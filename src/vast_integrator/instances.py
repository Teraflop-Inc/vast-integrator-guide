"""Create an instance, wait until it is ready, destroy it (page sections 1, 4 and 5)."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from vast_integrator.client import VastClient
from vast_integrator.offers import Offer

Runtype = Literal["args", "ssh", "ssh_direct", "jupyter"]

# Statuses that never reach "running" (Vast's OpenAPI "poll trap").
TERMINAL_STATUSES = frozenset({"exited", "offline", "unknown"})
OCI_FAILURE_MARKER = "OCI runtime create failed"


@dataclass(frozen=True)
class CreateSpec:
    """What to run. Maps to the ``PUT /api/v0/asks/{id}/`` body.

    Args:
        image: Docker image.
        label: From ``cleanup.make_label``. Required: unlabeled instances cannot be swept.
        disk_gb: Fixed at create time. Use the same value as the search's ``disk_gb``.
        command: Run as ``sh -c command`` with ``runtype="args"``.
        runtype: ``"args"`` keeps the image's entrypoint. The others replace it with Vast's.
        ports: Container ports to expose; each maps to a random external port.
        env: Plain environment variables. The client adds the tool tag.
        max_runtime_s: If set, ``onstart`` arms an on-box destroy after this many seconds
            (``cleanup.onstart_deadline``), so a lost tool still stops the bill.
        image_login: Registry credentials for private images.
    """

    image: str
    label: str
    disk_gb: int
    command: str
    runtype: Runtype = "args"
    ports: tuple[int, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    max_runtime_s: int | None = None
    image_login: str | None = None

    def to_body(self, *, bid: float | None, tool_tag: str) -> dict:
        """The create request body. ``onstart`` must stay under 4048 characters."""
        raise NotImplementedError


@dataclass(frozen=True)
class ReadyInstance:
    """An instance that is running, has its ports mapped, and passed the caller's check."""

    id: int
    public_ip: str
    ports: dict[int, int]  # container port -> external port, from the instance's "ports" field
    ssh_host: str | None
    ssh_port: int | None
    raw: dict


def create_instance(client: VastClient, offer: Offer, spec: CreateSpec, *, bid: float | None = None) -> int:
    """Rent one offer and return the instance ID (``new_contract``).

    Sends ``cancel_unavail: true``. If the response is a failure but carries a
    ``new_contract``, that instance exists (stopped) and is destroyed before raising:
    dstack and the vast-ai-skill both saw this on low bids and taken offers.

    Raises:
        OfferUnavailable: the offer was taken.
        VastError: any other refusal.
    """
    raise NotImplementedError


def create_first_available(
    client: VastClient, offers: Iterable[Offer], spec: CreateSpec, *, bid_for=None, max_attempts: int = 5
) -> tuple[int, Offer]:
    """Try offers in order until one rents. ``bid_for(offer)`` returns the bid for
    interruptible offers (see ``bids.choose_bid``). Returns the instance ID and the offer."""
    raise NotImplementedError


def get_instance(client: VastClient, instance_id: int) -> dict | None:
    """``GET /api/v0/instances/{id}/``. Returns ``None`` when Vast returns no instance."""
    raise NotImplementedError


def wait_ready(
    client: VastClient,
    instance_id: int,
    *,
    ports: Iterable[int] = (),
    deadline_s: float = 900,
    poll_s: float = 10,
    check=None,
    destroy_on_failure: bool = True,
) -> ReadyInstance:
    """Poll until the instance is ready, or fail fast.

    Ready means: ``actual_status == "running"``, ``public_ipaddr`` set, every port in
    ``ports`` present in the instance's ``ports`` field, and ``check(ready)`` returns
    True if given (for example an HTTP health check).

    Fails on ``TERMINAL_STATUSES``, on ``created`` with ``OCI_FAILURE_MARKER`` in
    ``status_msg``, and at the deadline. With ``destroy_on_failure``, destroys the
    instance first, because a stuck instance still bills its disk.

    Raises:
        InstanceFailed, ReadyTimeout.
    """
    raise NotImplementedError


def destroy_instance(client: VastClient, instance_id: int, *, confirm_s: float = 120) -> None:
    """``DELETE /api/v0/instances/{id}/``, idempotent: ``no_such_instance`` counts as done.

    Then confirms by polling until the instance is gone, because a destroy response
    alone has been seen to report success without destroying (user report, CLI).

    Raises:
        DestroyNotConfirmed: still listed after ``confirm_s``.
    """
    raise NotImplementedError
