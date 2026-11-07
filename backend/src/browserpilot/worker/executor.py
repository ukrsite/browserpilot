"""Action execution against a task context (architecture 6.2, 6.3).

The executor receives only already-validated typed actions, re-checks the allowlist, resolves
element refs through the table built by the matching snapshot, injects credentials through the
``SecretStore`` and extracts ``record_effect`` deterministically from the post-submit URL.
"""

# ruff: noqa: E501 - embedded JavaScript

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from browserpilot.contracts.actions import (
    Click,
    ElementVisible,
    Fill,
    LoadIdle,
    Navigate,
    ReadSnapshot,
    Select,
    TextHidden,
    TextVisible,
    WaitFor,
)
from browserpilot.contracts.snapshot import (
    REF_RE,
    Button,
    InputNode,
    SanitizedSnapshot,
    SelectNode,
)
from browserpilot.contracts.worker_rpc import (
    DescribeSubmitResponse,
    ErrorClass,
    ExecuteRequest,
    ExecutionResult,
    FindRecordsError,
    FindRecordsRequest,
    FindRecordsResponse,
    FoundRecord,
    Intervention,
    InterventionKind,
    LoginResponse,
    PayloadMismatch,
    RecordEffect,
    SubmitField,
    SubmitsInfo,
    SubmitTarget,
)
from browserpilot.domain.allowlist import normalize_path
from browserpilot.domain.approval_payload import (
    ApprovalPayload,
    PayloadField,
    PayloadProfile,
    PayloadSubmits,
    PayloadTarget,
    payload_hash,
)
from browserpilot.domain.params_rules import match_customers
from browserpilot.worker.contexts import TaskContext
from browserpilot.worker.detectors import classify, page_signals
from browserpilot.worker.network_guard import UNVERIFIABLE_HASH, ArmedSubmit
from browserpilot.worker.sanitizer import Masker, extract_snapshot
from browserpilot.worker.sanitizer.rules import (
    CREDENTIAL_AUTOCOMPLETE,
    CREDENTIAL_MASK,
)
from browserpilot.worker.secrets import SecretStore, UnknownSecretError

MSG_MAX = 300

LIVE_FIELDS_JS = r"""
(el, cfg) => {
  const f = el.form;
  if (!f) return null;
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const CRED = new Set(cfg.credential);
  const out = [];
  for (const c of Array.from(f.elements)) {
    const tag = c.localName;
    if (!['input', 'select', 'textarea'].includes(tag)) continue;
    if (!c.name || c.disabled) continue;
    const type = tag === 'input' ? (c.type || 'text') : tag;
    if (['submit', 'button', 'image', 'reset'].includes(type)) continue;
    if ((type === 'checkbox' || type === 'radio') && !c.checked) continue;
    let label = '';
    if (c.labels && c.labels.length) label = Array.from(c.labels).map((l) => l.textContent).join(' ');
    if (!clean(label)) label = c.getAttribute('aria-label') || c.getAttribute('placeholder') || c.name;
    const ac = (c.getAttribute('autocomplete') || '').toLowerCase().split(/\s+/);
    const cred = type === 'password' || ac.some((t) => CRED.has(t));
    // A file input's FormData contribution is its selected file's name ('' when untouched),
    // never the c.value fake path: the guard compares against the multipart body itself.
    out.push({ name: c.name, label: clean(label), type, hidden: type === 'hidden', credential: cred,
               value: cred ? (c.value ? '1' : '')
                     : type === 'file' ? (c.files.length ? c.files[0].name : '') : c.value });
  }
  return { fields: out, path: location.pathname };
}
"""


class ExecError(Exception):
    def __init__(self, error_class: ErrorClass, message: str, status: str = "failed") -> None:
        super().__init__(message)
        self.error_class: ErrorClass = error_class
        self.message = message
        self.status = status


@dataclass(frozen=True)
class LiveForm:
    path: str
    fields: list[PayloadField]


def _clip(msg: str) -> str:
    return msg if len(msg) <= MSG_MAX else msg[: MSG_MAX - 1] + "…"


class Executor:
    def __init__(self, secrets: SecretStore, masker: Masker) -> None:
        self._secrets = secrets
        self._masker = masker

    # ---- snapshot ---------------------------------------------------------------------------

    async def snapshot(self, ctx: TaskContext) -> SanitizedSnapshot:
        await self._settle(ctx)
        ctx.snapshot_seq += 1
        seq = ctx.snapshot_seq
        try:
            snap = await extract_snapshot(
                ctx.page, seq=seq, allowlist=ctx.allowlist, masker=self._masker
            )
        except PlaywrightError:
            await self._settle(ctx)  # a navigation was in flight: retry once
            snap = await extract_snapshot(
                ctx.page, seq=seq, allowlist=ctx.allowlist, masker=self._masker
            )
        ctx.nodes = snap.ref_table()
        ctx.latest_seq = seq
        return snap

    @staticmethod
    async def _settle(ctx: TaskContext) -> None:
        try:
            await ctx.page.wait_for_load_state("load", timeout=5000)
        except PlaywrightTimeout:
            pass

    # ---- ref resolution ---------------------------------------------------------------------

    @staticmethod
    def _locator(ctx: TaskContext, ref: str) -> Any:
        m = REF_RE.match(ref)
        if m is None or int(m.group(1)) != ctx.latest_seq or ref not in ctx.nodes:
            raise ExecError("element_not_found", "stale or unknown element ref")
        return ctx.page.locator(f'[data-bp-ref="{ref}"]')

    # ---- login ------------------------------------------------------------------------------

    async def login(self, ctx: TaskContext) -> LoginResponse:
        """Log in with the profile's credential refs; sets the ``authenticated`` flag."""
        ctx.relogin_used = False  # a fresh login owns the session-expiry grace again (6.4)
        profile = ctx.profile
        user_ref = next((n for n in profile.credential_ref_names if "user" in n), None)
        pass_ref = next((n for n in profile.credential_ref_names if "pass" in n), None)
        if user_ref is None or pass_ref is None:
            return LoginResponse(
                authenticated=False,
                error_class="unknown",
                error_message="profile declares no username/password credential refs",
            )
        try:
            await self._goto(ctx, profile.login_url)
            snap = await self.snapshot(ctx)
            nodes = list(snap.ref_table().values())
            user_in = next(
                (
                    n
                    for n in nodes
                    if isinstance(n, InputNode) and n.credential and n.input_type != "password"
                ),
                None,
            )
            pass_in = next(
                (n for n in nodes if isinstance(n, InputNode) and n.input_type == "password"),
                None,
            )
            submit = next(
                (
                    n
                    for n in nodes
                    if isinstance(n, Button)
                    and n.submits is not None
                    and normalize_path(n.submits.action_path) == profile.login_path
                ),
                None,
            )
            if user_in is None or pass_in is None or submit is None:
                raise ExecError("element_not_found", "login form not found")
            await self._fill(ctx, user_in.ref, None, user_ref)
            await self._fill(ctx, pass_in.ref, None, pass_ref)
            snap = await self.snapshot(ctx)  # fresh refs after the fills
            submit_now = next(
                n
                for n in snap.ref_table().values()
                if isinstance(n, Button)
                and n.submits is not None
                and normalize_path(n.submits.action_path) == profile.login_path
            )
            await self._click(ctx, submit_now.ref, None, step_id="login")
        except ExecError as exc:
            return LoginResponse(
                authenticated=False,
                error_class=exc.error_class,
                error_message=_clip(exc.message),
            )
        except (PlaywrightError, PlaywrightTimeout) as exc:
            return LoginResponse(
                authenticated=False,
                error_class=self._classify(ctx, exc)[0],
                error_message=_clip(self._classify(ctx, exc)[1]),
            )
        return LoginResponse(authenticated=ctx.authenticated, snapshot=await self.snapshot(ctx))

    # ---- find_records -----------------------------------------------------------------------

    async def find_records(
        self, ctx: TaskContext, req: FindRecordsRequest
    ) -> FindRecordsResponse | FindRecordsError:
        if not ctx.authenticated:
            return FindRecordsError(
                error_class="unknown", error_message="context is not authenticated"
            )
        search = ctx.profile.customer_search
        if search is None:
            return FindRecordsError(
                error_class="unknown", error_message="profile has no customer_search"
            )
        id_re = re.compile(search.id_href_regex)
        rows: list[dict[str, str | None]] = []
        seen: set[str] = set()
        try:
            for page_no in range(1, search.max_pages + 1):
                url = (
                    f"{ctx.profile.origin}{search.path}?{search.query_param}="
                    f"{quote(req.name_normalized, safe='')}&page={page_no}"
                    f"&page_size={search.page_size}"
                )
                await self._goto(ctx, url)
                if ctx.last_status is not None and ctx.last_status >= 500:
                    # An error page must not read as "no results": an empty table and a server error
                    # are different facts (TC-3.5a). Fail the lookup the same way the execute path
                    # fails a 5xx navigation, so the orchestrator retries it as a failed attempt.
                    return FindRecordsError(
                        error_class="app_5xx",
                        error_message=f"application returned HTTP {ctx.last_status}",
                        pages_visited=page_no,
                    )
                raw: list[dict[str, Any]] = await ctx.page.eval_on_selector_all(
                    search.row_selector,
                    """(rows, cfg) => rows.map((r) => {
                        const t = (sel) => { const e = sel ? r.querySelector(sel) : null;
                                             return e ? e.textContent : null; };
                        return { name: t(cfg.name), email: t(cfg.email),
                                 links: Array.from(r.querySelectorAll('a[href]'))
                                   .map((a) => ({ href: a.getAttribute('href'), text: a.textContent })) };
                    })""",
                    {"name": search.name_selector, "email": search.email_selector},
                )
                fresh = 0
                for r in raw:
                    link = next((lk for lk in r["links"] if id_re.search(lk["href"] or "")), None)
                    if link is None:
                        continue  # "no results" rows carry no record link
                    rec_id = id_re.search(link["href"]).group("id")  # type: ignore[union-attr]
                    if rec_id in seen:
                        continue
                    seen.add(rec_id)
                    fresh += 1
                    # The record link text is the name regardless of column layout.
                    name = " ".join((link["text"] or r["name"] or "").split())
                    email = " ".join((r["email"] or "").split()) or None
                    rows.append({"id": rec_id, "name": name, "email": email})
                if fresh == 0:
                    break
            else:
                # Never an empty page within the bound: the source keeps producing new rows.
                # Stop and say so — an unbounded walk would read the application dry.
                return FindRecordsError(
                    error_class="app_unrecoverable",
                    error_message=(
                        f"page_walk_exhausted after {search.max_pages} pages "
                        f"(page_size={search.page_size})"
                    ),
                    pages_visited=search.max_pages,
                )
        except ExecError as exc:
            return FindRecordsError(error_class=exc.error_class, error_message=_clip(exc.message))
        except (PlaywrightError, PlaywrightTimeout) as exc:
            cls, msg = self._classify(ctx, exc)
            return FindRecordsError(error_class=cls, error_message=_clip(msg))
        matches = match_customers(rows, req.name_normalized, req.email)
        return FindRecordsResponse(
            count=len(matches),
            matches=[
                FoundRecord(id=str(m["id"]), name=str(m["name"]), email=m["email"]) for m in matches
            ],
        )

    # ---- describe_submit --------------------------------------------------------------------

    async def describe_submit(self, ctx: TaskContext, ref: str) -> DescribeSubmitResponse:
        node = ctx.nodes.get(ref)
        self._locator(ctx, ref)  # stale-ref check
        if not isinstance(node, Button) or node.submits is None:
            raise ExecError("element_not_found", "ref is not a submit control")
        live = await self._live_form(ctx, ref)
        return DescribeSubmitResponse(
            form_id=node.submits.form_id,
            target=SubmitTarget(
                ref=ref,
                role="button",
                name=node.name,
                form_id=node.submits.form_id,
                submits=SubmitsInfo(
                    method=node.submits.method, action_path=node.submits.action_path
                ),
            ),
            fields=[
                SubmitField(
                    name=f.name,
                    label=f.label,
                    type=f.type,
                    hidden=f.hidden,
                    value=f.value,
                    present=f.present,
                )
                for f in live.fields
            ],
        )

    async def _live_form(self, ctx: TaskContext, ref: str) -> LiveForm:
        """The browser's actual FormData for the form the click will submit (hidden included)."""
        loc = ctx.page.locator(f'[data-bp-ref="{ref}"]')
        raw = await loc.evaluate(LIVE_FIELDS_JS, {"credential": list(CREDENTIAL_AUTOCOMPLETE)})
        if raw is None:
            raise ExecError("element_not_found", "control is not inside a form")
        anti = set(ctx.profile.antiforgery_fields)
        fields: list[PayloadField] = []
        for f in raw["fields"]:
            label = self._masker.mask_text(f["label"])
            name = self._masker.mask_text(f["name"])
            if f["name"] in anti:
                fields.append(
                    PayloadField(
                        name=name,
                        label=label,
                        type=f["type"],
                        hidden=f["hidden"],
                        value=None,
                        present=True,
                    )
                )
                continue
            value = (
                (CREDENTIAL_MASK if f["value"] else "")
                if f["credential"]
                else self._masker.mask_text(f["value"])
            )
            fields.append(
                PayloadField(
                    name=name, label=label, type=f["type"], hidden=f["hidden"], value=value
                )
            )
        return LiveForm(path=raw["path"], fields=fields)

    def _payload(
        self,
        ctx: TaskContext,
        step_id: str,
        click: Click,
        node: Button,
        fields: list[PayloadField],
        page_path: str,
    ) -> ApprovalPayload:
        assert node.submits is not None  # noqa: S101
        kind = ctx.profile.record_forms.get(
            normalize_path(node.submits.action_path) or "", "unknown"
        )
        return ApprovalPayload(
            task_id=ctx.task_id,
            step_id=step_id,
            approval_kind="sensitive_action",
            action=click,
            target=PayloadTarget(
                ref=click.target,
                role="button",
                name=node.name,
                form_id=node.submits.form_id,
                submits=PayloadSubmits(
                    method=node.submits.method, action_path=node.submits.action_path
                ),
            ),
            page_path=page_path,
            fields=fields,
            record_kind=kind,
            profile=PayloadProfile(
                id=ctx.profile.id, currency_default=ctx.profile.default_currency
            ),
        )

    # ---- execute ----------------------------------------------------------------------------

    async def execute(self, ctx: TaskContext, req: ExecuteRequest) -> ExecutionResult:
        if ctx.locked:
            return ExecutionResult(
                status="blocked", error_class="locked", error_message="context is locked"
            )
        action = req.action
        ctx.guard.blocked.clear()
        ctx.notes.clear()
        record_effect: RecordEffect | None = None
        try:
            if isinstance(action, Navigate):
                await self._goto(ctx, action.url)
            elif isinstance(action, Click):
                mismatch, record_effect = await self._click(
                    ctx, action.target, req.expected_form_hash, step_id=req.step_id, action=action
                )
                if mismatch is not None:
                    return await self._result(
                        ctx,
                        "failed",
                        error_class="payload_mismatch",
                        error_message="live form differs from the approved payload; nothing was sent",
                        payload_mismatch=PayloadMismatch(observed_hash=mismatch),
                        snapshot=False,  # refs stay valid so the orchestrator can re-describe
                    )
            elif isinstance(action, Fill):
                await self._fill(ctx, action.target, action.text, action.value_ref)
            elif isinstance(action, Select):
                await self._select(ctx, action)
            elif isinstance(action, WaitFor):
                await self._wait_for(ctx, action)
            elif isinstance(action, ReadSnapshot):
                pass
            else:  # pragma: no cover - the discriminated union cannot yield another type
                raise ExecError("unknown", "unsupported action", "blocked")
        except ExecError as exc:
            return await self._result(
                ctx,
                exc.status,
                error_class=exc.error_class,
                error_message=exc.message,
                snapshot=exc.status != "blocked",
            )
        except (PlaywrightError, PlaywrightTimeout) as exc:
            cls, msg = self._classify(ctx, exc)
            status = "blocked" if cls in ("navigation_blocked", "network_guard") else "failed"
            return await self._result(ctx, status, error_class=cls, error_message=msg)
        kind = await self._detect(ctx)
        if kind is not None:
            if kind == "session_expired" and not ctx.relogin_used:
                # One silent pass: the orchestrator owns re-login; the worker never re-authenticates.
                ctx.relogin_used = True
            else:
                ctx.locked = True  # no further action may touch the browser (SI-9)
                return await self._result(
                    ctx,
                    "blocked",
                    error_class="intervention",
                    error_message=f"human intervention required ({kind})",
                    intervention=Intervention(kind=kind),
                    snapshot=False,
                )
        if (
            ctx.last_status is not None
            and ctx.last_status >= 500
            and isinstance(action, Navigate | Click)
        ):
            return await self._result(
                ctx,
                "failed",
                error_class="app_5xx",
                error_message=f"application returned HTTP {ctx.last_status}",
            )
        return await self._result(ctx, "succeeded", record_effect=record_effect)

    async def _result(
        self,
        ctx: TaskContext,
        status: str,
        *,
        error_class: ErrorClass | None = None,
        error_message: str | None = None,
        record_effect: RecordEffect | None = None,
        payload_mismatch: PayloadMismatch | None = None,
        intervention: Intervention | None = None,
        snapshot: bool = True,
    ) -> ExecutionResult:
        snap: SanitizedSnapshot | None = None
        if snapshot and status != "blocked":
            try:
                snap = await self.snapshot(ctx)
            except (PlaywrightError, PlaywrightTimeout):
                snap = None
        sp = urlsplit(ctx.page.url)
        observed = (
            (sp.path or "/") + (f"?{sp.query}" if sp.query else "")
            if sp.scheme in ("http", "https")
            else None
        )
        return ExecutionResult(
            status=status,  # type: ignore[arg-type]
            error_class=error_class,
            error_message=_clip(error_message) if error_message else None,
            observed_url_path=observed,
            record_effect=record_effect,
            payload_mismatch=payload_mismatch,
            intervention=intervention,
            snapshot=snap,
        )

    async def _detect(self, ctx: TaskContext) -> InterventionKind | None:
        """6.4 detectors run on the raw DOM after every action, before any snapshot."""
        try:
            signals = await page_signals(ctx.page, ctx.profile, ctx.last_status or 200)
        except (PlaywrightError, PlaywrightTimeout):  # page died mid-action: nothing to detect
            return None
        return classify(signals, authenticated=ctx.authenticated)

    # ---- primitives -------------------------------------------------------------------------

    async def _goto(self, ctx: TaskContext, url: str) -> None:
        check = ctx.allowlist.check_url(url)
        if not check.ok:
            raise ExecError("navigation_blocked", f"navigation refused: {check.code}", "blocked")
        before = len(ctx.guard.blocked)
        try:
            await ctx.page.goto(url, wait_until="load")
        except PlaywrightError as exc:
            if len(ctx.guard.blocked) > before:
                raise ExecError(
                    "navigation_blocked",
                    f"navigation blocked by the network guard: {ctx.guard.blocked[-1]}",
                    "blocked",
                ) from exc
            if isinstance(exc, PlaywrightTimeout):
                # The contract classifies a navigation timeout to the profile origin as app_unreachable
                # (api_contracts: "connection refused/reset OR navigation timeout to the profile origin") --
                # the url just passed the allowlist, so a load that never completes is the application not
                # answering. Element/wait-condition timeouts keep the plain "timeout" class in _classify.
                raise ExecError(
                    "app_unreachable", "the application did not respond (navigation timeout)"
                ) from exc
            raise
        if len(ctx.guard.blocked) > before and not self._on_allowed_page(ctx):
            raise ExecError("navigation_blocked", "navigation left the allowed area", "blocked")

    @staticmethod
    def _on_allowed_page(ctx: TaskContext) -> bool:
        return ctx.allowlist.check_url(ctx.page.url).ok

    async def _fill(
        self, ctx: TaskContext, ref: str, text: str | None, value_ref: str | None
    ) -> None:
        loc = self._locator(ctx, ref)
        if value_ref is not None:
            node = ctx.nodes.get(ref)
            if value_ref not in ctx.profile.credential_ref_names or not self._secrets.has(
                value_ref
            ):
                raise ExecError("unknown", f"unknown credential ref {value_ref!r}", "blocked")
            if not isinstance(node, InputNode) or not node.credential:
                raise ExecError(
                    "unknown", "value_ref is only allowed on credential fields", "blocked"
                )
            try:
                value = self._secrets.resolve(value_ref)
            except UnknownSecretError as exc:
                raise ExecError(
                    "unknown", f"unknown credential ref {value_ref!r}", "blocked"
                ) from exc
            self._masker.register(value)
            await loc.fill(value)
        else:
            node = ctx.nodes.get(ref)
            if isinstance(node, InputNode) and node.credential:
                raise ExecError("unknown", "text is not allowed on credential fields", "blocked")
            await loc.fill(text or "")

    async def _select(self, ctx: TaskContext, action: Select) -> None:
        loc = self._locator(ctx, action.target)
        if not isinstance(ctx.nodes.get(action.target), SelectNode):
            raise ExecError("element_not_found", "ref is not a select control")
        try:
            await loc.select_option(value=action.option, timeout=3000)
        except PlaywrightTimeout:
            await loc.select_option(label=action.option)

    async def _wait_for(self, ctx: TaskContext, action: WaitFor) -> None:
        cond = action.condition
        t = action.timeout_ms
        if isinstance(cond, TextVisible):
            await ctx.page.get_by_text(cond.text).first.wait_for(state="visible", timeout=t)
        elif isinstance(cond, TextHidden):
            await ctx.page.get_by_text(cond.text).first.wait_for(state="hidden", timeout=t)
        elif isinstance(cond, ElementVisible):
            await self._locator(ctx, cond.target).wait_for(state="visible", timeout=t)
        elif isinstance(cond, LoadIdle):
            await ctx.page.wait_for_load_state("networkidle", timeout=t)

    async def _click(
        self,
        ctx: TaskContext,
        ref: str,
        expected_hash: str | None,
        *,
        step_id: str,
        action: Click | None = None,
    ) -> tuple[str | None, RecordEffect | None]:
        """Click. Returns ``(observed_hash_on_mismatch, record_effect)``."""
        loc = self._locator(ctx, ref)
        node = ctx.nodes.get(ref)
        submit = node.submits if isinstance(node, Button) else None
        click = action or Click(type="click", target=ref)
        if expected_hash is not None:
            if not isinstance(node, Button) or submit is None:
                raise ExecError("element_not_found", "expected_form_hash needs a submit control")
            live = await self._live_form(ctx, ref)
            observed = payload_hash(
                self._payload(ctx, step_id, click, node, live.fields, live.path)
            )
            if observed != expected_hash:
                return observed, None
            ctx.guard.arm(self._armed(ctx, step_id, click, node, live, expected_hash))
        was_login_submit = (
            submit is not None and normalize_path(submit.action_path) == ctx.profile.login_path
        )
        try:
            if submit is None:
                await loc.click()
            else:
                # Observe the submit's own response before reading the effect: an app that rejects a
                # submit re-renders the SAME URL with HTTP 200, and ``wait_for_load_state`` alone passes
                # trivially on the still-loaded old document — the banner could be read too early
                # (TC-18.1/18.3: a rejected submit must leave a FAILED step). The settle after the wait
                # covers the redirect case, whose final document may still be loading.
                method = submit.method
                action_path = normalize_path(submit.action_path) or ""
                try:
                    async with ctx.page.expect_response(
                        lambda r: r.request.method == method
                        and normalize_path(urlsplit(r.url).path) == action_path,
                        timeout=5000,
                    ):
                        await loc.click()
                except PlaywrightTimeout:
                    pass  # no matching response in the window: blocked or unchanged page — later checks apply
            await self._settle(ctx)
        finally:
            armed = ctx.guard.disarm()
        if armed is not None:
            if armed.mismatch_hash is not None:
                return armed.mismatch_hash, None
            if armed.unarmed_write or (armed.matched and not armed.verified):
                # Fail closed: a write other than the approved one was attempted, or the
                # approved target was seen without a successful hash check.
                return UNVERIFIABLE_HASH, None
        if ctx.guard.blocked and not self._on_allowed_page(ctx):
            raise ExecError(
                "navigation_blocked", "navigation blocked by the network guard", "blocked"
            )
        path = normalize_path(urlsplit(ctx.page.url).path or "/") or "/"
        if was_login_submit and path != ctx.profile.login_path and ctx.allowlist.path_allowed(path):
            ctx.authenticated = True
        effect = None
        if submit is not None:
            effect = await self._record_effect(ctx, normalize_path(submit.action_path) or "")
        return None, effect

    def _armed(
        self,
        ctx: TaskContext,
        step_id: str,
        click: Click,
        node: Button,
        live: LiveForm,
        expected_hash: str,
    ) -> ArmedSubmit:
        assert node.submits is not None  # noqa: S101
        anti = set(ctx.profile.antiforgery_fields)

        def hasher(pairs: list[tuple[str, str]]) -> str:
            pool = list(live.fields)
            fields: list[PayloadField] = []
            for name, value in pairs:
                meta = next((f for f in pool if f.name == self._masker.mask_text(name)), None)
                if meta is not None:
                    pool.remove(meta)
                if name in anti:
                    fields.append(
                        PayloadField(
                            name=name,
                            label=meta.label if meta else name,
                            type=meta.type if meta else "hidden",
                            hidden=meta.hidden if meta else True,
                            value=None,
                            present=True,
                        )
                    )
                    continue
                masked = (
                    CREDENTIAL_MASK
                    if meta is not None and meta.type == "password" and value
                    else self._masker.mask_text(value)
                )
                fields.append(
                    PayloadField(
                        name=self._masker.mask_text(name),
                        label=meta.label if meta else name,
                        type=meta.type if meta else "text",
                        hidden=meta.hidden if meta else False,
                        value=masked,
                    )
                )
            return payload_hash(self._payload(ctx, step_id, click, node, fields, live.path))

        return ArmedSubmit(
            action_path=normalize_path(node.submits.action_path) or "",
            method=node.submits.method,
            expected_hash=expected_hash,
            hasher=hasher,
        )

    async def _record_effect(self, ctx: TaskContext, action_path: str) -> RecordEffect | None:
        """Deterministic record id from the post-submit URL (or selector), never model text."""
        kind = ctx.profile.record_forms.get(action_path)
        if kind is None:
            return None
        path = urlsplit(ctx.page.url).path
        for ex in ctx.profile.record_extractors:
            if ex.kind != kind:
                continue
            if ex.url_path_regex is not None:
                m = re.search(ex.url_path_regex, path)
                if m is not None:
                    return RecordEffect(kind=kind, id=m.group("id"))
            elif ex.selector is not None:
                loc = ctx.page.locator(ex.selector).first
                if await loc.count():
                    text = (await loc.text_content() or "").strip()
                    if text:
                        return RecordEffect(kind=kind, id=text)
        text = (await ctx.page.inner_text("body")).casefold()
        for needle in ctx.profile.unrecoverable_errors:
            if needle.casefold() in text:
                raise ExecError("app_unrecoverable", f"application rejected the submit ({needle})")
        # A form the app rejected with field errors answers HTTP 200 and re-renders behind a validation
        # banner (TC-18.1): no record id on the page and nothing unrecoverable was declared, yet the
        # submit did not create anything -- that is a FAILED step, and it belongs to the consecutive
        # counter under a non-app class so repeated rejections cap at CONSECUTIVE_FAILURES_EXCEEDED
        # (class-precedence reading, TC-18.3/18.6/18.10; the app_-prefixed classes are what make a cap
        # report MOCK_APP_ERROR). Scoped to the form page itself: a rejection re-renders the form at the
        # action path, while a redirect to login or a challenge page is the intervention detector's
        # domain, not a validation banner's.
        if normalize_path(urlsplit(ctx.page.url).path) == action_path:
            rejected = ctx.page.locator(".field-error, [role='alert']").first
            if await rejected.count():
                raise ExecError(
                    "form_rejected", "the application re-rendered the form with validation errors"
                )
        return None

    @staticmethod
    def _classify(ctx: TaskContext, exc: Exception) -> tuple[ErrorClass, str]:
        msg = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        if ctx.guard.blocked:
            return "network_guard", f"request blocked by the network guard: {ctx.guard.blocked[-1]}"
        if isinstance(exc, PlaywrightTimeout):
            return "timeout", "timed out waiting for the page or element"
        if "ERR_CONNECTION" in msg or "ERR_NAME_NOT_RESOLVED" in msg or "ERR_ADDRESS" in msg:
            return "app_unreachable", "the application is unreachable"
        return "unknown", msg
