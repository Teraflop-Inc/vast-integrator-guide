"""Create, watch, list and destroy instances (page sections 1, 4, 5 and 6)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from vast_integrator.client import VastClient
from vast_integrator.errors import (
    DestroyNotConfirmed,
    InstanceFailed,
    OfferUnavailable,
    OutcomeUnknown,
    ReadyTimeout,
    VastError,
)
from vast_integrator.offers import Offer

Runtype = Literal["args", "ssh", "ssh_direct", "jupyter"]

# Vast's OpenAPI "poll trap": these never reach "running".
TERMINAL_STATUSES = frozenset({"exited", "offline", "unknown"})
OCI_FAILURE_MARKER = "OCI runtime create failed"
ONSTART_MAX = 4048


@dataclass(frozen=True)
class CreateSpec:
    """What to run. Maps to the ``PUT /api/v0/asks/{id}/`` body.

    Args:
        image: Docker image.
        label: From ``cleanup.make_label`` without an attempt; ``create_first_available``
            adds one per attempt. Required: unlabeled instances cannot be swept.
        disk_gb: Fixed at create time. Use the same value as the search's ``disk_gb``.
        command: With ``runtype="args"``, run as ``sh -c command`` (the image's ENTRYPOINT,
            if any, receives these as arguments). With the other runtypes, run from
            ``onstart`` after Vast's own entrypoint.
        runtype: ``"args"`` keeps the image's entrypoint and gives no SSH. The others
            replace the entrypoint with Vast's, which sets up SSH or Jupyter.
        ports: Container ports to expose; each maps to a random external port.
        env: Plain environment variables. The tool tag ``__SOURCE`` is added.
        max_runtime_s: If set, the instance destroys itself after this many seconds
            (``cleanup.self_destroy_line``), so a lost tool still stops the bill.
        image_login: Registry credentials for private images, as Vast expects them
            (``-u <user> -p <token> <registry>``).
    """

    image: str
    label: str
    disk_gb: int
    command: str = ""
    runtype: Runtype = "args"
    ports: tuple[int, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    max_runtime_s: int | None = None
    image_login: str | None = None

    def to_body(self, *, label: str, bid: float | None, tool_tag: str) -> dict:
        from vast_integrator.cleanup import self_destroy_line

        env: dict[str, str] = {**self.env, "__SOURCE": tool_tag}
        for p in self.ports:
            env[f"-p {p}:{p}"] = "1"
        script = self.command
        if self.max_runtime_s:
            script = self_destroy_line(self.max_runtime_s) + "\n" + script
        body: dict[str, Any] = {
            "image": self.image,
            "disk": self.disk_gb,
            "label": label,
            "runtype": self.runtype,
            "env": env,
            "cancel_unavail": True,
        }
        if self.runtype == "args":
            if script:
                body["args"] = ["sh", "-c", script]
        elif script:
            if len(script) > ONSTART_MAX:
                raise ValueError(f"onstart is {len(script)} characters; Vast's limit is {ONSTART_MAX}")
            body["onstart"] = script
        if self.image_login:
            body["image_login"] = self.image_login
        if bid is not None:
            body["price"] = round(bid, 5)
        return body


@dataclass(frozen=True)
class Rental:
    """A create that went through."""

    instance_id: int
    offer: Offer
    label: str
    bid: float | None
    adopted: bool = False  # True when found by label after a create with no clear answer


@dataclass(frozen=True)
class ReadyInstance:
    """An instance that is running, has its ports mapped, and passed the caller's check."""

    id: int
    public_ip: str
    ports: dict[int, int]  # container port -> external port, from the instance's "ports" field
    ssh_host: str | None
    ssh_port: int | None
    raw: dict


# ---------- create ----------


def create_instance(
    client: VastClient, offer: Offer, spec: CreateSpec, *, label: str | None = None, bid: float | None = None
) -> int:
    """Rent one offer and return the instance ID (``new_contract``). Never retried.

    Sends ``cancel_unavail: true``, so a taken offer or a losing bid creates nothing.
    If a failure still carries a ``new_contract``, that instance exists (stopped) and is
    destroyed before raising: dstack and the vast-ai-skill both saw this.

    Raises:
        OfferUnavailable: 404 or 410 ``no_such_ask``: the offer was taken or the bid lost.
        OutcomeUnknown: no clear answer; the instance may exist. Look it up by label.
        VastError: any other refusal.
    """
    body = spec.to_body(label=label or spec.label, bid=bid, tool_tag=client.tool_name)
    status, data = client.send("PUT", f"/api/v0/asks/{offer.id}/", json=body, idempotent=False)
    if 200 <= status < 300 and data.get("success") and data.get("new_contract"):
        return int(data["new_contract"])
    if data.get("new_contract"):
        destroy_instance(client, int(data["new_contract"]))
    msg = f"create on offer {offer.id}: HTTP {status} {data.get('msg') or data.get('error') or data}"
    if status in (404, 410):
        raise OfferUnavailable(msg, status=status, body=data)
    raise VastError(msg, status=status, body=data)


def create_first_available(
    client: VastClient,
    offers: Iterable[Offer],
    spec: CreateSpec,
    *,
    bids_for: Callable[[Offer], list[float]] | None = None,
    max_offers: int = 5,
    adopt_wait_s: float = 30,
    on_event: Callable[[str], None] = lambda _msg: None,
) -> Rental:
    """Try offers in order until one rents.

    For interruptible offers, ``bids_for(offer)`` returns the bids to try, lowest first
    (see ``bids.bid_ladder``). Each create attempt is labeled ``<spec.label>:a<n>``.

    A create with no clear answer is never resent. The instance is looked up by its
    attempt label for ``adopt_wait_s`` and adopted if found. If not, the attempt number
    goes up before the next create, so an instance that shows up late carries an older
    label, and this function destroys it if it sees it; otherwise the sweep will.

    Raises:
        ValueError: an interruptible offer came up and ``bids_for`` is None. Without a
            price the create would rent on-demand instead.
        VastError: no offer rented after ``max_offers`` offers.
    """
    from vast_integrator.cleanup import make_label

    tool, _, run_id = spec.label.partition(":")
    attempt = 1
    tried = 0
    for offer in offers:
        if tried >= max_offers:
            break
        tried += 1
        if offer.kind == "bid" and bids_for is None:
            raise ValueError(f"offer {offer.id} is interruptible; pass bids_for (see bids.bids_for_offer)")
        bids: list[float | None] = list(bids_for(offer)) if (bids_for and offer.kind == "bid") else [None]
        for bid in bids:
            label = make_label(tool, run_id, attempt)
            try:
                iid = create_instance(client, offer, spec, label=label, bid=bid)
                return Rental(iid, offer, label, bid)
            except OfferUnavailable as exc:
                on_event(f"offer {offer.id} bid {bid}: unavailable ({exc.status})")
                continue
            except OutcomeUnknown as exc:
                on_event(f"offer {offer.id}: {exc}; looking for it by label {label}")
                found = _adopt(client, tool, run_id, attempt, adopt_wait_s, on_event)
                if found is not None:
                    return Rental(found, offer, label, bid, adopted=True)
                attempt += 1
                break
            except VastError as exc:
                on_event(f"offer {offer.id}: refused: {exc}")
                break
    raise VastError(f"no offer rented after trying {tried} offer(s)")


def _adopt(client: VastClient, tool: str, run_id: str, attempt: int, wait_s: float, on_event) -> int | None:
    from vast_integrator.cleanup import label_prefix, parse_label

    deadline = client.monotonic() + wait_s
    while True:
        mine: list[int] = []
        for inst in find_by_prefix(client, label_prefix(tool) + run_id + ":"):
            parsed = parse_label(inst.get("label") or "", tool)
            if not parsed or parsed[0] != run_id:
                continue
            if parsed[1] == attempt:
                mine.append(int(inst["id"]))
            elif parsed[1] is not None and parsed[1] < attempt:
                on_event(f"destroying {inst['id']}: a late instance from attempt {parsed[1]}")
                destroy_instance(client, int(inst["id"]))
        if mine:
            mine.sort()
            for extra in mine[1:]:
                destroy_instance(client, extra)
            return mine[0]
        if client.monotonic() >= deadline:
            return None
        client.sleep(5)


# ---------- watch ----------


def get_instance(client: VastClient, instance_id: int) -> dict | None:
    """``GET /api/v0/instances/{id}/``. ``None`` when Vast returns no instance (destroyed)."""
    status, data = client.send("GET", f"/api/v0/instances/{instance_id}/")
    if status == 404:
        return None
    if status >= 400:
        raise VastError(f"get instance {instance_id}: HTTP {status} {data}", status=status, body=data)
    inst = data.get("instances")
    return inst or None


def mapped_ports(inst: dict) -> dict[int, int]:
    """``{"8080/tcp": [{"HostIp": "0.0.0.0", "HostPort": "41234"}]}`` -> ``{8080: 41234}``."""
    out: dict[int, int] = {}
    for key, binds in (inst.get("ports") or {}).items():
        port = key.split("/")[0]
        if port.isdigit() and binds:
            out[int(port)] = int(binds[0]["HostPort"])
    return out


def is_outbid(inst: dict) -> bool:
    """True when an interruptible instance was paused because a higher bid took its GPU.

    Vast sets ``intended_status`` (and ``cur_state``) to ``stopped`` within a second, while
    ``actual_status`` can still say ``running``, so read ``intended_status``. A user's own
    stop of an interruptible instance looks the same.
    """
    stopped = "stopped" in ((inst.get("intended_status") or "").lower(), (inst.get("actual_status") or "").lower())
    return bool(inst.get("is_bid")) and stopped


def wait_ready(
    client: VastClient,
    instance_id: int,
    *,
    ports: Iterable[int] = (),
    deadline_s: float = 900,
    poll_s: float = 10,
    check: Callable[[ReadyInstance], bool] | None = None,
    destroy_on_failure: bool = True,
    on_status: Callable[[dict], None] = lambda _inst: None,
) -> ReadyInstance:
    """Poll until the instance is ready, or fail fast.

    Ready means: ``actual_status == "running"``, ``public_ipaddr`` set, every port in
    ``ports`` present in the instance's ``ports`` field, and ``check(ready)`` returns
    True if given (for example an HTTP health check on your service).

    Fails on ``TERMINAL_STATUSES``, on ``created`` with ``OCI_FAILURE_MARKER`` in
    ``status_msg``, on an outbid, on an instance that is gone, and at the deadline.
    With ``destroy_on_failure``, destroys the instance first, because a stuck instance
    still bills its disk.

    Raises:
        InstanceFailed, ReadyTimeout.
    """
    want = set(ports)
    end = client.monotonic() + deadline_s
    last: dict = {}
    while True:
        inst = get_instance(client, instance_id)
        if inst is None:
            raise InstanceFailed(
                f"instance {instance_id} is gone", instance_id=instance_id, actual_status="gone", status_msg=""
            )
        last = inst
        on_status(inst)
        actual = (inst.get("actual_status") or "").lower()
        msg = inst.get("status_msg") or ""
        reason = ""
        if actual in TERMINAL_STATUSES:
            reason = f"status {actual}"
        elif OCI_FAILURE_MARKER in msg:
            reason = "the image cannot start"
        elif is_outbid(inst):
            reason = "outbid"
        if reason:
            if destroy_on_failure:
                destroy_instance(client, instance_id)
            raise InstanceFailed(
                f"instance {instance_id}: {reason}: {msg[:200]}",
                instance_id=instance_id,
                actual_status=actual or "outbid",
                status_msg=msg,
            )
        if actual == "running" and inst.get("public_ipaddr"):
            mapped = mapped_ports(inst)
            if want <= mapped.keys():
                ready = ReadyInstance(
                    id=instance_id,
                    public_ip=str(inst["public_ipaddr"]).strip(),
                    ports=mapped,
                    ssh_host=inst.get("ssh_host"),
                    ssh_port=inst.get("ssh_port"),
                    raw=inst,
                )
                if check is None or check(ready):
                    return ready
        if client.monotonic() >= end:
            break
        client.sleep(poll_s)
    if destroy_on_failure:
        destroy_instance(client, instance_id)
    raise ReadyTimeout(
        f"instance {instance_id} not ready after {deadline_s:.0f}s "
        f"(last status {last.get('actual_status')!r}: {(last.get('status_msg') or '')[:200]})"
    )


# ---------- list and destroy ----------


def list_instances(
    client: VastClient, *, select_filters: dict | None = None, select_cols: list[str] | None = None
) -> Iterator[dict]:
    """Every instance on the account, from ``GET /api/v1/instances/``, following
    ``next_token`` (pages of 25). The v0 list endpoint returns HTTP 410.

    ``select_filters`` supports ``eq``, ``neq``, ``gt``, ``gte``, ``lt``, ``lte``, ``in``,
    ``notin`` on stored columns such as ``id``, ``label`` and ``actual_status``. There is
    no prefix match (``like`` returns 400), so ``find_by_prefix`` filters on this side.
    """
    params: dict[str, Any] = {"limit": 25}
    if select_filters:
        params["select_filters"] = select_filters
    if select_cols:
        params["select_cols"] = select_cols
    token = None
    while True:
        if token:
            params["after_token"] = token
        data = client.request("GET", "/api/v1/instances/", params=params)
        yield from data.get("instances") or []
        token = data.get("next_token")
        if not token:
            return


def find_by_label(client: VastClient, label: str) -> list[dict]:
    """Instances with exactly this label, filtered on the server."""
    return list(list_instances(client, select_filters={"label": {"eq": label}}))


def find_by_prefix(client: VastClient, prefix: str) -> list[dict]:
    """Instances whose label starts with ``prefix``, in any state, stopped included."""
    return [i for i in list_instances(client) if (i.get("label") or "").startswith(prefix)]


def destroy_instance(client: VastClient, instance_id: int, *, confirm_s: float = 120) -> None:
    """``DELETE /api/v0/instances/{id}/``, idempotent: an instance that is already gone
    counts as destroyed.

    Then confirms by listing until the instance is gone, because a destroy response
    alone has been seen to report success without destroying (user report, CLI).

    Raises:
        DestroyNotConfirmed: still listed after ``confirm_s``.
    """
    status, data = client.send("DELETE", f"/api/v0/instances/{instance_id}/")
    gone_already = status == 404 or data.get("error") == "no_such_instance"
    if status >= 400 and not gone_already:
        raise VastError(f"destroy {instance_id}: HTTP {status} {data}", status=status, body=data)
    end = client.monotonic() + confirm_s
    while True:
        left = list(list_instances(client, select_filters={"id": {"eq": instance_id}}, select_cols=["id"]))
        if not left:
            return
        if client.monotonic() >= end:
            raise DestroyNotConfirmed(f"instance {instance_id} still listed {confirm_s:.0f}s after destroy")
        client.sleep(3)
