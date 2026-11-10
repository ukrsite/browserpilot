# ruff: noqa: E501
"""T3 release-tier suite (plan S9): excluded from every pre-release run by ``--ignore=tests/nfr/release``.

``make release-run`` executes exactly this directory against a fresh stack and ``scripts/release_gate_report.py``
turns the JUnit output plus ``reports/budget-warnings.json`` into the G0–G8 gate report and
``reports/release-run.json`` (schema per plan §157). File-name order is execution order (pytest collects
alphabetically): throughput → decision latency → determinism flake → approval-window soak → persistence scan
→ audit-chain integrity → cold start. The cold-start file tears the volumes down and brings the stack up
with Docker-assigned host ports, which poisons every cached httpx client — nothing may run after it.

Ops note: the test override sets the ``local`` logging driver, so ``docker compose logs <service>`` prints
nothing — read process logs with ``docker logs <container>`` (compose project prefix, e.g.
``$(docker ps --filter name=$COMPOSE_PROJECT_NAME --format '{{.Names}}' | grep orchestrator)``).
"""
