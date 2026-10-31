# ruff: noqa: E501
"""Mock-DB half of TC-25.5 (the umbrella TC is owned by S7a; this file carries no `tc` tag).

search_path hijack: a superuser fixture creates TEMP relations named like the seed tables in the very session that calls
``test_reset()`` (as ``mock_test``). The definer function pins ``search_path = pg_catalog, pg_temp`` and qualifies every
relation, so it must still truncate and reseed the REAL ``public`` tables and leave the temp ones untouched.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.db


def test_test_reset_ignores_temp_relations_with_seed_table_names(mock_api, mock_super):
    rows = mock_super.statements([  # type: ignore[attr-defined]
        ("INSERT INTO public.customers (name, email) VALUES ('Marker Customer', 'marker@x.example.test')", []),
        ("CREATE TEMP TABLE customers (id bigint, name text)", []),
        ("CREATE TEMP TABLE jobs (id bigint)", []),
        ("CREATE TEMP TABLE invoices (id bigint)", []),
        ("CREATE TEMP TABLE faults (name text)", []),
        ("INSERT INTO pg_temp.customers VALUES (1, 'temp row')", []),
        ("SET ROLE mock_test", []),
        ("SELECT public.test_reset()", []),
        ("RESET ROLE", []),
        ("SELECT (SELECT count(*) FROM public.customers) AS real_customers, "
         "(SELECT count(*) FROM public.customers WHERE name = 'Marker Customer') AS marker, "
         "(SELECT count(*) FROM pg_temp.customers) AS temp_customers", []),
    ])
    assert rows == [{"real_customers": 37, "marker": 0, "temp_customers": 1}]
