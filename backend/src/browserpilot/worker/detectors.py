"""Human-intervention detectors (architecture 6.4, SI-9).

``classify`` maps a page-signal snapshot onto one of the intervention kinds. It fires only on
deterministic evidence — a challenge widget, a one-time-code input, the profile's own MFA/CAPTCHA
paths, an HTTP 401/403 with a denial phrase, the login-failure string the profile declares, or a
landing on the login path while the context still believes it is authenticated. The document
title is deliberately never scanned: pages title themselves "About our CAPTCHA policy" all the
time, and a multi-word needle ("verification code", not "verification") keeps prose benign.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.worker_rpc import InterventionKind

if TYPE_CHECKING:
    from playwright.async_api import Page

TEXT_CAP = 4000  # innerText budget for the scan; needles are short and appear early

_DENIED_TEXT = ("access denied", "not permitted", "permission denied", "forbidden")
_CAPTCHA_TEXT = ("captcha", "not a robot")
_MFA_TEXT = ("verification code", "two-factor", "two factor", "authenticator")


@dataclass(frozen=True)
class Signals:
    """Everything ``classify`` may look at — assembled from the page and the profile."""

    path: str = "/"
    status: int = 200
    title: str = ""  # carried for logs/tests; classify never reads it
    text: str = ""
    otp_input: bool = False
    sitekey: bool = False
    grecaptcha: bool = False
    hcaptcha: bool = False
    turnstile: bool = False
    login_path: str = "/login"
    mfa_paths: list[str] = field(default_factory=list)
    captcha_paths: list[str] = field(default_factory=list)
    login_failure_text: str = ""


def classify(s: Signals, authenticated: bool = False) -> InterventionKind | None:
    """The 6.4 decision table. ``None`` means the page is not an intervention."""
    if s.status == 401:
        return "access_denied"
    low = s.text.casefold()
    if s.status == 403 and any(n in low for n in _DENIED_TEXT):
        return "access_denied"
    if s.sitekey or s.grecaptcha or s.hcaptcha or s.turnstile:
        return "captcha"
    if s.path in s.captcha_paths or any(n in low for n in _CAPTCHA_TEXT):
        return "captcha"
    if s.otp_input or s.path in s.mfa_paths or any(n in low for n in _MFA_TEXT):
        return "mfa"
    needle = s.login_failure_text.casefold()
    if needle and needle in low:
        return "login_failed"
    if s.path == s.login_path:
        return "session_expired" if authenticated else None
    return None


SIGNALS_JS = r"""
(cfg) => {
  const q = (sel) => {
    try { return document.querySelector(sel) !== null; } catch (e) { return false; }
  };
  const t = document.body && document.body.innerText ? document.body.innerText : '';
  return {
    path: location.pathname,
    title: document.title,
    text: t.slice(0, cfg.textCap),
    otp_input: q('input[autocomplete="one-time-code"]') || q('input[name*="otp" i]')
      || q('input[id*="otp" i]'),
    sitekey: q('[data-sitekey]'),
    grecaptcha: q('.g-recaptcha'),
    hcaptcha: q('.h-captcha'),
    turnstile: q('.cf-turnstile'),
  };
}
"""


async def page_signals(page: Page, profile: BrowserProfile, status: int) -> Signals:
    """Read the current page's detector signals (raw DOM — masking is the sanitizer's job)."""
    raw: dict[str, object] = await page.evaluate(SIGNALS_JS, {"textCap": TEXT_CAP})
    det = profile.detectors
    return Signals(
        path=str(raw["path"]),
        status=status,
        title=str(raw["title"]),
        text=str(raw["text"]),
        otp_input=bool(raw["otp_input"]),
        sitekey=bool(raw["sitekey"]),
        grecaptcha=bool(raw["grecaptcha"]),
        hcaptcha=bool(raw["hcaptcha"]),
        turnstile=bool(raw["turnstile"]),
        login_path=profile.login_path,
        mfa_paths=list(det.mfa_paths),
        captcha_paths=list(det.captcha_paths),
        login_failure_text=profile.login_failure_text,
    )
