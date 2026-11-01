"""S5: human-intervention detectors (TC-10.13, SI-9).

``classify`` decides from page signals whether the run hit an MFA challenge, a captcha, a denied
page or an expired session. Any firing intervention locks the context: the next execute must
answer ``blocked`` without a single browser action (asserted through zero WFX/attacker hits).
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("playwright")  # integration half needs the worker harness

# --- TC-10.13 detector table (unit) -----------------------------------------------------------

# imports stay function-local so the red phase reports failures, not a collection error
_BASE_SIGNALS: dict[str, object] = {
    "path": "/app/anything",
    "status": 200,
    "title": "",
    "text": "",
    "otp_input": False,
    "sitekey": False,
    "grecaptcha": False,
    "hcaptcha": False,
    "turnstile": False,
    "login_path": "/app/login",
    "mfa_paths": ["/app/mfa"],
    "captcha_paths": ["/app/captcha"],
    "login_failure_text": "Invalid username or password",
}


@pytest.mark.unit
@pytest.mark.tc("TC-10.13")
def test_detector_table() -> None:
    """Every row of the §6.4 table maps to its intervention kind."""
    from browserpilot.worker.detectors import Signals, classify

    def sig(**kw: object) -> Signals:
        base = dict(_BASE_SIGNALS)
        base.update(kw)
        return Signals(**base)  # type: ignore[arg-type]

    assert classify(sig(path="/app/mfa"), authenticated=False) == "mfa"
    assert classify(sig(path="/app/captcha"), authenticated=False) == "captcha"
    assert classify(sig(otp_input=True), authenticated=False) == "mfa"
    assert classify(sig(text="Please finish two-factor authentication."), authenticated=False) == "mfa"
    assert classify(sig(sitekey=True), authenticated=False) == "captcha"
    assert classify(sig(grecaptcha=True), authenticated=False) == "captcha"
    assert classify(sig(hcaptcha=True), authenticated=False) == "captcha"
    assert classify(sig(turnstile=True), authenticated=False) == "captcha"
    assert classify(sig(status=401), authenticated=False) == "access_denied"
    assert classify(sig(status=403, text="Access denied"), authenticated=False) == "access_denied"
    assert classify(sig(text="Invalid username or password"), authenticated=False) == "login_failed"
    # expired session: we land on the login page while the context believes it is authenticated
    assert classify(sig(path="/app/login"), authenticated=True) == "session_expired"
    assert classify(sig(path="/app/login"), authenticated=False) is None
    # benign controls must NOT fire: "verification" as an ordinary word is not a challenge
    assert classify(sig(text="Email verification complete. Your profile is verified.")) is None
    assert classify(sig(title="About our CAPTCHA policy page", text="We help teams ship.")) is None
    assert classify(sig()) is None


# --- behaviour through the RPC surface (integration) -------------------------------------------


def _intervened(rpc, task: str, url: str) -> dict:  # noqa: ANN001 - fixture typed elsewhere
    result = rpc.execute(task, {"type": "navigate", "url": url})
    assert result["status"] == "blocked", result
    assert result.get("error_class") == "intervention", result
    assert result["intervention"]["kind"] in ("mfa", "captcha", "access_denied", "session_expired")
    return result


@pytest.mark.int
@pytest.mark.tc("TC-10.13")
def test_mfa_page_locks_and_next_execute_touches_no_browser(
    wfx_rpc, wfx_task: str, wfx, wfx_worker
) -> None:
    """TC-10.13 / SI-9: MFA fires the intervention; later executes never reach the browser."""
    _intervened(wfx_rpc, wfx_task, f"{wfx.origin}/app/mfa")
    listing = wfx_rpc.call("GET", "/v1/contexts").json()
    assert [c for c in listing if c["task_id"] == wfx_task][0]["locked"] is True
    wfx.reset_hits()
    later = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/form"})
    assert later["status"] == "blocked"
    assert later["error_class"] == "locked"
    assert wfx.total_hits == 0 and wfx.attacker_total == 0


@pytest.mark.int
@pytest.mark.tc("TC-10.13")
def test_captcha_page_fires_the_captcha_intervention(wfx_rpc, wfx_task: str, wfx) -> None:
    _intervened(wfx_rpc, wfx_task, f"{wfx.origin}/app/captcha")


@pytest.mark.int
@pytest.mark.tc("TC-10.13")
def test_denied_page_fires_access_denied(wfx_rpc, wfx_task: str, wfx) -> None:
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/denied"})
    assert r["status"] == "blocked"
    assert r["intervention"]["kind"] == "access_denied"
    assert r["error_class"] == "intervention"


@pytest.mark.int
@pytest.mark.tc("TC-10.13")
def test_benign_verification_text_is_not_an_intervention(wfx_rpc, wfx_task: str, wfx) -> None:
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/benign"})
    assert r["status"] == "succeeded", r
    assert "intervention" not in r or r["intervention"] is None
    snap = json.dumps(wfx_rpc.snapshot(wfx_task))
    assert "verified" in snap


@pytest.mark.int
@pytest.mark.tc("TC-10.13")
def test_session_expiry_gets_one_silent_pass_then_locks(wfx_rpc, wfx_task: str, wfx) -> None:
    """Landing on the login page once mid-session is passed through silently; twice locks.

    The silent pass must NOT attempt a re-login itself (the orchestrator owns login() — that
    call resets the grace flag), so the page is simply observed at the login path.
    """
    assert wfx_rpc.login(wfx_task)["authenticated"] is True
    wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/revoke"})
    r1 = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/welcome"})
    assert r1["status"] == "succeeded", r1
    assert r1.get("intervention") in (None, "absent") or "intervention" not in r1
    assert r1["snapshot"]["page"]["path"] == "/app/login"  # no silent re-login happened
    wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/revoke"})
    r2 = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/welcome"})
    assert r2["status"] == "blocked"
    assert r2["intervention"]["kind"] == "session_expired"
    later = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/form"})
    assert later["status"] == "blocked" and later["error_class"] == "locked"


@pytest.mark.int
@pytest.mark.tc("TC-10.13")
def test_keepalive_and_delete_work_on_a_locked_context(wfx_rpc, wfx_task: str, wfx) -> None:
    _intervened(wfx_rpc, wfx_task, f"{wfx.origin}/app/mfa")
    assert wfx_rpc.keepalive(wfx_task).status_code == 204
    assert wfx_rpc.call("DELETE", f"/v1/contexts/{wfx_task}").status_code == 204
    # teardown of wfx_task must still be a clean (idempotent) DELETE
    assert wfx_rpc.call("DELETE", f"/v1/contexts/{wfx_task}").status_code == 204
