"""Labels, listing, the orphan sweep, and the on-box deadline (page section 6)."""

from collections.abc import Container, Iterator
from dataclasses import dataclass
from datetime import timedelta

from vast_integrator.client import VastClient

# dstack found 60 works; Vast does not document a limit.
MAX_LABEL_LEN = 60


def make_label(tool: str, owner: str, run_id: str) -> str:
    """``<tool>-<owner>-<run_id>``, cut to ``MAX_LABEL_LEN``. The tool prefix is what the
    sweep matches on, so it is never cut. Which characters Vast accepts in instance
    labels is not documented; this keeps to ``[a-z0-9-]`` until checked."""
    raise NotImplementedError


def label_prefix(tool: str) -> str:
    """The prefix every label from this tool starts with."""
    raise NotImplementedError


def list_instances(client: VastClient, *, select_filters: dict | None = None) -> Iterator[dict]:
    """Every instance on the account, from ``GET /api/v1/instances/``, following
    ``next_token`` (pages of 25). The v0 list endpoint returns HTTP 410.

    ``select_filters`` supports ``eq``, ``neq``, ``gt``, ``gte``, ``lt``, ``lte``, ``in``,
    ``notin`` on stored columns such as ``label`` and ``actual_status``. There is no
    prefix match (``like`` returns 400), so prefix filtering happens in ``find_by_prefix``.
    """
    raise NotImplementedError


def find_by_prefix(client: VastClient, prefix: str) -> list[dict]:
    """Instances whose label starts with ``prefix``, in any state, stopped included."""
    raise NotImplementedError


@dataclass(frozen=True)
class SweepResult:
    destroyed: list[int]
    skipped_known: list[int]
    skipped_young: list[int]
    failed: dict[int, str]


def sweep_orphans(
    client: VastClient,
    *,
    prefix: str,
    known_ids: Container[int],
    grace: timedelta = timedelta(minutes=15),
    dry_run: bool = False,
) -> SweepResult:
    """Destroy instances with this tool's label prefix that the tool does not know
    about and that are older than ``grace`` (from ``start_date``).

    Includes stopped instances: an outbid instance keeps billing storage. Each destroy
    is confirmed by listing (``instances.destroy_instance``). Run it when the tool
    starts and on a schedule.
    """
    raise NotImplementedError


def onstart_deadline(max_runtime_s: int) -> str:
    """A shell line for ``onstart`` that destroys the instance after ``max_runtime_s``,
    using ``CONTAINER_ID`` and ``CONTAINER_API_KEY`` from the instance's own
    environment (read from ``/proc/1/environ`` if the shell lacks them). Uses ``curl``
    against the REST API, so it does not need the ``vastai`` CLI in the image.

    The user's account key is never sent to the instance.
    """
    raise NotImplementedError
