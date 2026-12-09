"""Errors a tool must tell apart, because each needs a different response."""

from typing import Any


class VastError(Exception):
    """Any error from the Vast API. Keeps the HTTP status and the parsed body for logs,
    because Vast's error bodies vary: JSON with ``success``/``error``/``msg``, JSON with
    only ``msg``, or plain text (kept as ``{"raw": ...}``)."""

    def __init__(self, message: str, *, status: int | None = None, body: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body


class RateLimited(VastError):
    """HTTP 429 after every retry. Vast sends no ``Retry-After``; the client backs off on its own."""


class TwoFactorRequired(VastError):
    """HTTP 401 asking for two-factor authentication (user report: the 2FA session
    lasts about a day). Retrying cannot fix it; tell the user what to run."""


class OfferUnavailable(VastError):
    """The offer was taken between search and create, or a bid was too low. Vast answers
    both with 404 or 410 ``no_such_ask`` and does not say which. Try the next bid or offer."""


class OutcomeUnknown(VastError):
    """A create was sent but no clear answer came back (a timeout, a dropped connection,
    or a 5xx). The instance may exist. Never resend the create: look it up by label."""


class InstanceFailed(VastError):
    """The instance reached a state it will not recover from on its own: ``exited``,
    ``offline``, ``unknown``, ``created`` with an ``OCI runtime create failed`` message,
    outbid (paused), or gone."""

    def __init__(self, message: str, *, instance_id: int, actual_status: str, status_msg: str) -> None:
        super().__init__(message)
        self.instance_id = instance_id
        self.actual_status = actual_status
        self.status_msg = status_msg


class ReadyTimeout(VastError):
    """The instance did not become ready before the deadline."""


class DestroyNotConfirmed(VastError):
    """Destroy was requested but the instance is still listed after the wait."""
