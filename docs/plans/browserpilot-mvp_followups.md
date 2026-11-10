# Follow-ups (browserpilot-mvp)

Filed: 2026-11-11. These items were deferred from the `merge-ready` run's gates by the project owner's
decision. Filing as GitHub issues is impossible for this account (`gh` token on `ukrsite/browserpilot`
reports `viewerPermission: READ`; triage or higher is needed to create issues), so the batch lives
here as the durable tracker, committed on `feat/browserpilot-mvp`. Each item is self-contained.

| # | Priority | Source | Item |
|---|----------|--------|------|
| 1 | MAJOR | G2 (Code Review) | `.github/workflows/release.yml` — the `live-provider-smoke` job is labelled "live" but passes on the scripted fake provider when no `*_API_KEY` secret is configured. The label must not be achievable without a real key: fail the job when the key is absent (or rename the artifact to `provider-smoke-scripted`). |
| 2 | MINOR | G2 | `frontend/tests/e2e/helpers/login.ts:52-56` and `frontend/src/app/login/page.tsx:50-53` — comments say a pre-hydration native submit yields a 405. Pinning the shipped Next.js 15.5.5 source shows the actual behaviour: Server-Action-bound forms fall back to a full **POST re-render** (rendered via the no-JS/action path, `formAction=""` → same URL) — `base-server.js:1279-1289`, `action-handler.js:370-381`, `app-render.js:1121-1142`. Update the two comments to the accurate semantics; the guard itself is unchanged. |
| 3 | MINOR | G2 | `frontend/src/app/tasks/new/page.tsx` — add `method="post"` to the task-submit form. It carries no credential fields, but the same pre-hydration GET-serialization vector exists in principle (see instinct `credential-form-get-serialization`); defence-in-depth, one attribute. |
| 4 | INFO | S9 + G-20 follow-up to decision (ratified) | The audit export materializes the full 1M-row page (peak RSS ~458–460 MB against the 200 MB QA working target). Budget now **ratified at 500 MB in PRD NFR-18**; streaming the export with a server-side cursor would restore the tighter target and is a genuine (post-MVP) product improvement, not a blocker. When that change lands, also update the `soft_budget` cap literal (200 MB) in `tests/nfr/test_budgets_n4_n6.py` so the recorded breach exception disappears from release reports. |
| 5 | MINOR | G2/G5 | No-JS regression spec: the pre-hydration / server-rendered form path (POST re-render fallback, see #2/#3) has no automated coverage — add a Playwright spec with `javaScriptEnabled: false` asserting login and task-submit forms still complete end to end against the mock app. |

Gate-2 and Gate-8 reports additionally deferred a tail of MINOR/INFO notes that were kept in the run's
session context rather than committed; they are not reconstructible from the tree. If wanted, re-run a
scoped review over `7494a10..8c19cdd` — the material findings they fed are already #1–#3 above.
