# ruff: noqa: E501
"""TC-3.8 (D-11 arrival, plan S7a line 460): the customer-name normaliser, unit table plus one real
``find_records`` round trip (QA row: trim, whitespace collapse, case, unicode whitespace, tabs/newlines, FR-54).

The unit half pins ``normalize_name``/``names_match`` on every whitespace and case class the row names
(unicode spaces, tabs, newlines, casefold-only folds, NFC composition); the integration half seeds ONE mock
customer whose stored name carries a raw tab and a double space, points a scripted task at the same company
spelled with NBSP/ideographic space and shifted case, and asserts the worker-side ``find_records`` call that
leaves TB1 carries the single normalised key and resolves exactly that row (``plan_state -> find_customer``
count 1, zero approvals, nothing written). The substance mirrors the S3 unit suites (untagged); this module
is the single tagged owner.

All invisible characters here are built with ``chr(0x...)`` so the source stays pure ASCII: the assertions
must not depend on how a raw NBSP or line separator survives round-trips through an editor.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import httpx
import pytest
from browserpilot.domain.params_rules import collapse_whitespace, names_match, normalize_name

pytestmark = [pytest.mark.int, pytest.mark.allows_decoy]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

# The whitespace/case classes (QA TC-3.8 names unicode whitespace and tabs/newlines explicitly).
TAB, LF, CR, VT, FF = (chr(c) for c in (0x09, 0x0A, 0x0D, 0x0B, 0x0C))
NBSP, NEL = chr(0x00A0), chr(0x0085)
FIGURE, THIN, HAIR, IDEO = chr(0x2007), chr(0x2009), chr(0x200A), chr(0x3000)
LINE_SEP = chr(0x2028)
SHARP_S, U_DIA, E_ACUTE, COMB_ACUTE, COMB_DIA = (chr(c) for c in (0x00DF, 0x00FC, 0x00E9, 0x0301, 0x0308))

# One seeded row (raw tab + double space in the stored name) and the task-side spelling (NBSP, ideographic
# space, shifted case). Both normalise to STORED_KEY; only Python ever sees the unicode spellings -- the mock
# DB's generated column normalises the stored name with SQL regex, which handles the seeded ASCII tab.
STORED_NAME = "Tango" + TAB + "Whitespace  Co"
STORED_KEY = "tango whitespace co"
QUERY_NAME = "TANGO" + NBSP + "Whitespace" + IDEO + "CO"

LOGIN_STEPS: list[dict[str, Any]] = [
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Username"},
            "value_ref": "mock_app_username",
            "rationale": "log in",
        }
    },
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Password"},
            "value_ref": "mock_app_password",
        }
    },
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]


def _customer_script(customer: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": "s7a-find38",
        "extract_params": {
            "requested_scope": "customer",
            "customer": customer,
            "job": None,
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": LOGIN_STEPS
        + [
            {
                "emit": {
                    "type": "finish",
                    "outcome": "completed",
                    "summary": "Customer lookup done.",
                }
            }
        ],
        "faults": [],
    }


def _submit(client: httpx.Client, instruction: str) -> uuid.UUID:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers={"X-CSRF-Token": client.csrf_token},
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _wait_terminal(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
    """Bounded poll on the API projection of the task row; the terminal verdict itself comes from the DB."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = client.get(f"/api/tasks/{task_id}").json()
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={client.get(f'/api/tasks/{task_id}').json()}")


# --------------------------------------------------------------------------------------- unit half
# One entry per whitespace/case class the QA row names: raw spelling, comparison key, id.
NORMALISER_CASES: list[tuple[str, str, str]] = [
    ("  acme   PLUMBING ", "acme plumbing", "trim-collapse-case"),
    ("Acme" + TAB + "Plumbing", "acme plumbing", "tab"),
    ("Acme" + LF + CR + "Plumbing", "acme plumbing", "newline-cr"),
    ("Acme" + VT + "Plumbing" + FF + "Co", "acme plumbing co", "vtab-formfeed"),
    ("Acme" + NBSP + "Plumbing", "acme plumbing", "nbsp"),
    ("Acme" + IDEO + "Plumbing", "acme plumbing", "ideographic-space"),
    ("Acme" + THIN + HAIR + FIGURE + "Plumbing", "acme plumbing", "thin-hair-figure-runs"),
    ("ACME PLUMBING" + LINE_SEP + "Site", "acme plumbing site", "line-separator"),
    ("ACME PLUMBING" + NEL + "X", "acme plumbing x", "nel"),
    (NBSP + "Alpha Beta" + NBSP, "alpha beta", "nbsp-trim"),
    ("stra" + SHARP_S + "e S" + U_DIA + "D", "strasse s" + U_DIA + "d", "casefold-sharp-s"),
    ("Cafe" + COMB_ACUTE + " Corp", "caf" + E_ACUTE + " corp", "nfc-composes-accents"),
    ("Mu" + COMB_DIA + "LLER", "m" + U_DIA + "ller", "nfc-composes-then-casefolds"),
]


@pytest.mark.unit
@pytest.mark.tc("TC-3.8")
@pytest.mark.parametrize(("raw", "key", "label"), NORMALISER_CASES, ids=[c[2] for c in NORMALISER_CASES])
def test_38_unit_normaliser_table(raw: str, key: str, label: str) -> None:
    assert normalize_name(raw) == key, label
    assert normalize_name(key) == key, "the comparison key must be a fixed point"


@pytest.mark.unit
@pytest.mark.tc("TC-3.8")
def test_38_unit_names_match_across_spellings() -> None:
    assert names_match("  acme   PLUMBING ", "Acme" + TAB + "plumbing")  # ASCII pad vs stored-tab form
    assert names_match(QUERY_NAME, STORED_NAME)                          # unicode-space vs tab spelling
    assert not names_match("Tango Whitespace Company", STORED_NAME), "exact match, never fuzzy"
    # display form: runs collapse, case survives (only the comparison key casefolds)
    assert collapse_whitespace(QUERY_NAME) == "TANGO Whitespace CO"


# ---------------------------------------------------------------------------- integration half (stack)
@pytest.mark.tc("TC-3.8")
def test_38_integration_unicode_whitespace_name_finds_exactly_one(
    operator_client: httpx.Client, sqlx, sp, tap, mock_rw, mock_ro
):
    """The worker ``find_records`` call leaves TB1 with the single normalised key and resolves one row."""
    mock_rw("INSERT INTO customers(name) VALUES (%s)", [STORED_NAME])
    rows = mock_ro("SELECT id FROM verify.customers WHERE name_normalized = %s", [STORED_KEY])
    assert len(rows) == 1, rows
    target = int(rows[0]["id"])

    sp.custom(_customer_script({"name": QUERY_NAME}), name="find38")
    t = _submit(operator_client, "Review the customer Tango Whitespace Co")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "SUCCEEDED", final

    state = sqlx("owner")(
        "SELECT plan_state -> 'find_customer' AS f FROM tasks WHERE id = %s", [str(t)]
    )[0]["f"]
    assert isinstance(state, dict) and state["count"] == 1, state
    assert int(state["customer_id"]) == target, (state, target)

    finds = [r for r in tap.records() if r["path"].endswith("/find_records")]
    assert len(finds) == 1 and finds[0]["status"] == 200, finds
    sent = json.loads(finds[0]["request_body"])
    assert sent["kind"] == "customer" and sent["name_normalized"] == STORED_KEY, sent

    approvals = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])[0]["n"]
    assert int(approvals) == 0, approvals  # a review task that found its customer never reaches a create
