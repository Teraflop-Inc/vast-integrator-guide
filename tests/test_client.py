import pytest
from fake_vast import Clock, FakeVast

from vast_integrator.client import TransportError, VastClient
from vast_integrator.errors import OutcomeUnknown, RateLimited, TwoFactorRequired, VastError


def test_429_backs_off_then_succeeds():
    fake, clock = FakeVast(), Clock()
    fake.throttle = 2
    data = fake.client(clock).request("POST", "/api/v0/bundles/", json={"limit": 1})
    assert data == {"offers": []}, "third try answers"
    assert clock.slept == [1.0, 2.0], "exponential backoff 1 s, 2 s"


def test_429_gives_up_with_rate_limited():
    fake = FakeVast()
    fake.throttle = 99
    with pytest.raises(RateLimited):
        fake.client(max_retries=3).request("GET", "/api/v1/instances/")
    assert len(fake.calls) == 4, "one try plus three retries"


def test_5xx_retried_for_reads_but_not_for_creates():
    fake = FakeVast()
    fake.fail_5xx = 1
    assert fake.client().request("GET", "/api/v1/instances/")["instances"] == [], "a read is retried after a 500"
    fake.fail_5xx = 1
    with pytest.raises(OutcomeUnknown):
        fake.client().send("PUT", "/api/v0/asks/1/", json={}, idempotent=False)
    assert sum(1 for c in fake.calls if c[1] == "/api/v0/asks/1/") == 1, "a create is never resent"


def test_network_error_never_sent_is_retried_even_for_creates():
    tries = []

    def transport(method, url, headers, body, timeout):
        tries.append(1)
        if len(tries) == 1:
            raise TransportError("connection refused", sent=False)
        return 200, '{"success": true, "new_contract": 7}'

    c = VastClient("k", tool_name="t", transport=transport, sleep=lambda s: None)
    assert c.send("PUT", "/api/v0/asks/1/", json={}, idempotent=False) == (200, {"success": True, "new_contract": 7})


def test_two_factor_401_is_its_own_error():
    def transport(method, url, headers, body, timeout):
        return 401, '{"success": false, "msg": "This action requires Two Factor Authentication"}'

    with pytest.raises(TwoFactorRequired):
        VastClient("k", tool_name="t", transport=transport).request("PUT", "/api/v0/asks/1/", json={})


def test_success_false_raises_with_body_and_plain_text_is_kept():
    def transport(method, url, headers, body, timeout):
        return (200, '{"success": false, "msg": "nope"}') if "a" in url else (403, "<html>denied</html>")

    c = VastClient("k", tool_name="t", base_url="https://x", transport=transport)
    with pytest.raises(VastError) as e:
        c.request("GET", "/a")
    assert e.value.body == {"success": False, "msg": "nope"}
    with pytest.raises(VastError) as e:
        c.request("GET", "/b")
    assert e.value.status == 403 and e.value.body == {"raw": "<html>denied</html>"}


def test_user_agent_names_the_tool_and_key_is_not_in_repr():
    seen = {}

    def transport(method, url, headers, body, timeout):
        seen.update(headers)
        return 200, "{}"

    c = VastClient("secret-key", tool_name="mytool/1.2", transport=transport)
    c.request("GET", "/x")
    assert seen["User-Agent"].startswith("mytool/1.2 ")
    assert "secret-key" not in repr(c)
