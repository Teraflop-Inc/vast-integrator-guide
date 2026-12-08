"""HTTP client for the Vast REST API (page section 9).

Raw REST, not the ``vastai`` CLI: the CLI exits 0 on most failures (user report), and an
unpinned SDK range broke SkyPilot's launches. One small client is easier to keep right.
"""

from typing import Any

BASE_URL = "https://console.vast.ai"


class VastClient:
    """Authenticated calls to ``console.vast.ai`` with rate-limit backoff.

    Args:
        api_key: The user's key. Ask for a key scoped to what the tool does. Never send
            it to an instance; instances have their own ``CONTAINER_API_KEY``.
        tool_name: Sent in the User-Agent and in each instance's env, so Vast can see
            which tool rented (for example ``"mytool/1.2"``).
        base_url: Overridable for tests.
        timeout: Seconds per request.
        max_retries: Retries on HTTP 429, with exponential backoff (1, 2, 4, ... s).
    """

    def __init__(
        self,
        api_key: str,
        *,
        tool_name: str,
        base_url: str = BASE_URL,
        timeout: float = 30.0,
        max_retries: int = 4,
    ) -> None:
        raise NotImplementedError

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict | None = None,
        raise_on_failure: bool = True,
    ) -> dict:
        """Send one request and return the parsed JSON body.

        Retries 429 with backoff, then raises ``RateLimited``. Raises
        ``TwoFactorRequired`` on a 401 that asks for 2FA. With ``raise_on_failure``,
        raises ``VastError`` on any other non-2xx status or on ``"success": false``,
        with the raw body attached. ``create_instance`` turns it off, because a failed
        create can still carry a ``new_contract`` that must be destroyed.
        """
        raise NotImplementedError

    def close(self) -> None:
        """Close the HTTP session."""
        raise NotImplementedError
