"""Labels, the orphan sweep (janitor), and the on-box deadline (page section 6)."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Container
from dataclasses import dataclass, field
from datetime import timedelta

from vast_integrator.client import VastClient
from vast_integrator.errors import VastError
from vast_integrator.instances import destroy_instance, find_by_prefix

SEP = ":"
# Vast accepted 100-character labels on 2026-12-09 and documents no limit; 60 matches dstack's names.
MAX_LABEL_LEN = 60
_PART = re.compile(r"[A-Za-z0-9._/@+=-]+")


def _check_part(name: str, value: str) -> None:
    # ":" separates the parts, so a run "a:a1" would claim run "a"'s attempt-1 instances.
    if not _PART.fullmatch(value):
        raise ValueError(f"{name} {value!r} must be non-empty and use only letters, digits and ._/@+=-")


def label_prefix(tool: str) -> str:
    """The prefix every label from this tool starts with, for example ``"mytool:"``."""
    _check_part("tool", tool)
    return tool + SEP


def make_label(tool: str, run_id: str, attempt: int | None = None) -> str:
    """``<tool>:<run_id>`` or ``<tool>:<run_id>:a<attempt>``.

    One label per create attempt lets a tool tell a late instance from an earlier,
    unclear create apart from the current one (see ``instances.create_first_available``).
    """
    label = label_prefix(tool) + run_id
    _check_part("run_id", run_id)
    if attempt is not None:
        label += f"{SEP}a{attempt}"
    if len(label) > MAX_LABEL_LEN:
        raise ValueError(f"label {label!r} is longer than {MAX_LABEL_LEN} characters")
    return label


def parse_label(label: str, tool: str) -> tuple[str, int | None] | None:
    """``(run_id, attempt)`` for one of this tool's labels, else ``None``."""
    m = re.fullmatch(re.escape(label_prefix(tool)) + r"([^:]+)(?::a(\d+))?", label or "")
    if not m:
        return None
    return m.group(1), None if m.group(2) is None else int(m.group(2))


@dataclass(frozen=True)
class SweepResult:
    destroyed: list[int] = field(default_factory=list)
    skipped_known: list[int] = field(default_factory=list)
    skipped_young: list[int] = field(default_factory=list)
    skipped_unstarted: list[int] = field(default_factory=list)
    failed: dict[int, str] = field(default_factory=dict)


def sweep_orphans(
    client: VastClient,
    *,
    prefix: str,
    known_ids: Container[int] = (),
    grace: timedelta = timedelta(minutes=15),
    run_finished: Callable[[str], bool | None] | None = None,
    dry_run: bool = False,
    now: Callable[[], float] = time.time,
) -> SweepResult:
    """Destroy instances with this label prefix that the tool does not know about.

    An instance is destroyed when it is older than ``grace`` (from ``start_date``).
    Vast leaves ``start_date`` empty until an instance first starts, and one stuck before
    that has no age. For those, ``run_finished(label)`` decides: True destroys, False or
    None leaves it in ``skipped_unstarted``. Pass a function that asks your own system
    whether the run in the label is over (the GitHub Actions runner asks GitHub).

    Includes stopped instances: a paused, outbid instance keeps billing storage. Each
    destroy is confirmed by listing. A failure is recorded and the sweep goes on.
    Run it when the tool starts and on a schedule.

    Raises:
        ValueError: ``prefix`` does not end with ``":"``. Without the separator, ``"gha"``
            would also match another tool's ``"gha-nightly:..."`` labels.
    """
    if not prefix.endswith(SEP):
        raise ValueError(f"prefix {prefix!r} must end with {SEP!r}; use label_prefix(tool)")
    result = SweepResult()
    t = now()
    for inst in find_by_prefix(client, prefix):
        iid = int(inst["id"])
        if iid in known_ids:
            result.skipped_known.append(iid)
            continue
        started = inst.get("start_date")
        if started:
            if t - float(started) < grace.total_seconds():
                result.skipped_young.append(iid)
                continue
        elif not (run_finished and run_finished(inst.get("label") or "")):
            result.skipped_unstarted.append(iid)
            continue
        if dry_run:
            result.destroyed.append(iid)
            continue
        try:
            destroy_instance(client, iid)
            result.destroyed.append(iid)
        except VastError as exc:
            result.failed[iid] = str(exc)
    return result


_DESTROY_SH = (
    "(sleep {secs}; "
    'e(){{ v=$(printenv "$1"); '
    '[ -n "$v" ] || v=$(tr \'\\0\' \'\\n\' </proc/1/environ | sed -n "s/^$1=//p"); echo "$v"; }}; '
    "K=$(e CONTAINER_API_KEY); I=$(e CONTAINER_ID); U=https://console.vast.ai/api/v0/instances/$I/; "
    "for n in 1 2 3 4 5 6; do "
    "if command -v curl >/dev/null; then "
    'printf \'Authorization: Bearer %s\\n\' "$K" | curl -fsS -m 30 -X DELETE -H @- "$U" && break; '
    'else printf %s "$K" | python3 -c "import sys,urllib.request as u;'
    "u.urlopen(u.Request(sys.argv[1],method='DELETE',"
    "headers={{'Authorization':'Bearer '+sys.stdin.read()}}),timeout=30)\" \"$U\" && break; fi; "
    "sleep 10; done) >/dev/null 2>&1 &"
)


def self_destroy_line(max_runtime_s: int) -> str:
    """A shell line that destroys the instance after ``max_runtime_s``, from inside it.

    Uses ``CONTAINER_ID`` and ``CONTAINER_API_KEY``, which Vast puts in every container
    (read from ``/proc/1/environ`` when the shell lacks them, as SSH sessions do). The key
    can only manage this one instance. It goes to curl on stdin, so it is not in ``ps``.
    Needs ``curl`` or ``python3`` in the image. Put it first in the command (runtype
    ``args``) or in ``onstart`` (runtypes ``ssh`` and ``jupyter``).

    The user's account key is never sent to the instance.
    """
    if max_runtime_s <= 0:
        raise ValueError("max_runtime_s must be positive")
    return _DESTROY_SH.format(secs=int(max_runtime_s))
