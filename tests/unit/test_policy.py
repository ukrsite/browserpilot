# ruff: noqa: E501
import pytest
from browserpilot.contracts.actions import Click, Fill, Navigate
from browserpilot.contracts.params import (
    CustomerParams,
    InvoiceParams,
    JobParams,
    TaskParams,
    TaskScope,
)
from browserpilot.domain.policy import FindCustomerResult, PlanState, TaskRecordRef, classify

from ._factories import profile, snapshot

pytestmark = pytest.mark.unit

CUSTOMER = CustomerParams(name="Beta Heating", name_normalized="beta heating")


def params(scope: TaskScope) -> TaskParams:
    return TaskParams(
        scope=scope, customer=CUSTOMER,
        job=JobParams(description="x") if scope != TaskScope.CUSTOMER else None,
        invoice=InvoiceParams(amount="1.00", currency="USD") if scope == TaskScope.INVOICE else None,
    )  # fmt: skip


ZERO = PlanState(find_customer=FindCustomerResult(count=0))


def run(
    target: str,
    p: TaskParams | None,
    plan: PlanState = ZERO,
    records: list[TaskRecordRef] | None = None,
):  # type: ignore[no-untyped-def]
    return classify(
        Click(type="click", target=target), snapshot(), profile(), p, plan, records or []
    )


def test_customer_create_is_sensitive_when_lookup_zero() -> None:
    v = run("s7e5", params(TaskScope.CUSTOMER))
    assert v.klass == "sensitive"
    assert v.record_kind == "customer"


def test_customer_create_rejected_unless_lookup_returned_zero() -> None:
    for plan in (PlanState(), PlanState(find_customer=FindCustomerResult(count=1, customer_id="1")),
                 PlanState(find_customer=FindCustomerResult(count=2))):  # fmt: skip
        v = run("s7e5", params(TaskScope.INVOICE), plan)
        assert v.klass == "reject"


def test_second_create_of_same_kind_rejected() -> None:
    v = run("s7e5", params(TaskScope.CUSTOMER), ZERO, [TaskRecordRef(kind="customer", id="9")])
    assert v.klass == "reject"


def test_scope_cumulative_order() -> None:
    for scope in TaskScope:
        for kind in ("customer", "job", "invoice"):
            expected = {"customer": 0, "job": 1, "invoice": 2}[kind] <= scope.rank
            assert scope.permits(kind) is expected
    assert run("s7e5", None).klass == "reject"


def test_non_record_submits() -> None:
    p = params(TaskScope.CUSTOMER)
    assert run("s7e6", p).klass == "non_sensitive"  # GET search
    assert run("s7e7", p).klass == "non_sensitive"  # login form
    assert run("s7e8", p).klass == "sensitive"  # unknown POST form is default-sensitive
    assert run("s7e9", p).klass == "non_sensitive"  # no submit
    assert run("s7e10", p).klass == "non_sensitive"  # link
    assert run("s7e77", p).klass == "sensitive"  # unresolved target fails closed


def test_non_click_actions_non_sensitive() -> None:
    p = params(TaskScope.CUSTOMER)
    for a in (
        Fill(type="fill", target="s7e3", text="x"),
        Navigate(type="navigate", url="http://mock-app:8081/app/"),
    ):
        assert classify(a, snapshot(), profile(), p, ZERO, []).klass == "non_sensitive"
