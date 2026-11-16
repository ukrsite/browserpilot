# Changelog

All notable changes to this project, newest first. Entries are grouped by UTC date.

## 2026-11-16

### Fix CI report-saving failures on Linux runners — 12:50 UTC
**Summary:** Late-night automated test runs no longer fail while saving their reports on the Linux test computers.
**Details:** The test setup now creates a shared coordination folder itself before starting the test environment. Previously the Linux runners created that folder under the system administrator account, which locked the test run out of writing its report files — even though every test had actually passed. The problem only occurred on the CI computers, never on developers' machines. A small guard test was added so the ordering cannot silently break again. Technical details: one-line change to the developer/test stack command — display-only tooling, no product, endpoint, database or deployment changes.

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
