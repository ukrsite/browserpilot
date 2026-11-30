# Changelog

All notable changes to this project, newest first. Entries are grouped by UTC date.

## 2026-11-30

### First green CI run: repair what is repairable — 19:34 UTC
**Summary:** Two broken automated checks (the dependency security scan and the UI test job) were repaired; three others stay red on purpose until a decision is made.
**Details:** The security scan now runs and fails on any known vulnerability, with a built-in self-test. The UI test job installs Python/uv first and no longer depends on old git history; one-time audits of finished features were retired and the lasting guards re-anchored. T0 unit, T1 backend and npm audit remain red by design (diagnosed in the findings doc, decision pending). Repairs verified locally, not yet on a CI runner.

## 2026-11-27

### Redesign the console and practice app in an editorial paper style — 15:12 UTC
**Summary:** Both screens now look like a clean printed page: warm off-white background, larger readable text and rounded black buttons, with the same status colours as before.
**Details:** The operator console and the practice business app share one new look: paper-toned background, sentence-case headings, pill-shaped buttons, thin-line panels, and a soft fade when moving between pages (off if reduced motion is set). Status colours and the coloured edge on each task are kept. Tables now scroll inside their panel on phones instead of spilling out. Display-only: no new endpoints, database or deployment changes.

## 2026-11-16

### Fix CI report-saving failures on Linux runners — 12:50 UTC
**Summary:** Late-night automated test runs no longer fail while saving their reports on the Linux test computers.
**Details:** The test setup now creates a shared coordination folder itself before starting the test environment. Previously the Linux runners created that folder under the system administrator account, which locked the test run out of writing its report files — even though every test had actually passed. The problem only occurred on the CI computers, never on developers' machines. A small guard test was added so the ordering cannot silently break again. Technical details: one-line change to the developer/test stack command — display-only tooling, no product, endpoint, database or deployment changes.

### Modernize the operator console and practice app — 09:23 UTC
**Summary:** The screens people use every day — the task console and the practice business app — look clearer and work better on small screens, without changing anything they can do.
**Details:** Console pages now handle slow or failed loads honestly: a loading placeholder, an empty list, and an error you can retry are three different looks. On phones the data tables scroll sideways instead of breaking every word in half. The approval queue, task trail, verification report, audit log, login and forms were refreshed to one design. The practice app got a visual restyle only — every button and field stays exactly where automation expects it. Display-only: no new endpoints, database, or deployment changes.

## 2026-11-10

### Complete BrowserPilot MVP — 21:30 UTC
**Summary:** BrowserPilot's full workflow is now in place: hand it browser work, a person approves risky actions, an independent check confirms the result, and a console shows the whole trail.
**Details:** Operators hand it browser work for customers, jobs and invoices; risky actions need a human approval, and an independent verifier confirms the app really recorded the result before success is reported. Load failures are never disguised as empty lists, and passwords cannot leak into browser history at login. Runs only against the local synthetic app with made-up data. Technical details: display-only console and database-enforced gates — no new endpoints, schema or deployment changes.

## 2026-10-30

### Add BrowserPilot walking skeleton — 23:28 UTC
**Summary:** A first working version now creates a customer in the practice business app, with a person approving it and the result checked independently.
**Details:** An operator can log in, submit a task, approve or reject the one customer-creating step, and the system then confirms the customer really exists before reporting success. Works only against the local practice app with made-up data; jobs, invoices, the web screens and most safety checks come in later slices. Technical details: adds the full local service stack, with database rules that stop the agent from approving its own actions.

### Start BrowserPilot MVP planning — 16:48 UTC
**Summary:** Planning has begun for BrowserPilot, an assistant that will handle customer, job and invoice admin in the browser; no working software yet.
**Details:** Documentation phase only: product requirements, use cases, architecture, threat model, API contracts, database schema, QA plan and an implementation plan are being written. No code has been written and nothing runs yet. The entry will be refreshed when the feature passes its quality gates.
