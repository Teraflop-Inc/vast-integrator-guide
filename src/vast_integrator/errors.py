"""Errors a tool must tell apart, because each needs a different response."""


class VastError(Exception):
    """Any error from the Vast API. Keeps the HTTP status and the raw body for logs,
    because Vast's error bodies vary: JSON with ``success``/``error``/``msg``, JSON with
    only ``msg``, or plain text."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


class RateLimited(VastError):
    """HTTP 429. Vast sends no ``Retry-After``; the client backs off on its own."""


class TwoFactorRequired(VastError):
    """HTTP 401 asking for two-factor authentication (user report: the 2FA session
    lasts about a day). Retrying cannot fix it; tell the user what to run."""


class OfferUnavailable(VastError):
    """The offer was taken between search and create. Try the next offer."""


class InstanceFailed(VastError):
    """The instance reached a state it will not recover from: ``exited``, ``offline``,
    ``unknown``, or ``created`` with an ``OCI runtime create failed`` message."""

    def __init__(self, message: str, *, instance_id: int, actual_status: str, status_msg: str) -> None:
        super().__init__(message)
        self.instance_id = instance_id
        self.actual_status = actual_status
        self.status_msg = status_msg


class ReadyTimeout(VastError):
    """The instance did not become ready before the deadline."""


class DestroyNotConfirmed(VastError):
    """Destroy was requested but the instance is still listed after the wait."""
