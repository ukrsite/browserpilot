import pytest
from browserpilot.domain.allowlist import Allowlist, normalize_path, split_origin
from hypothesis import given
from hypothesis import strategies as st

pytestmark = pytest.mark.unit

AL = Allowlist.build("http://mock-app:8081", ["/app/"])


@pytest.mark.parametrize(
    "url",
    ["http://mock-app:8081/app/", "http://mock-app:8081/app/customers?q=a#x",
     "HTTP://MOCK-APP:8081/app/customers/new", "http://mock-app:8081/app/./customers/../jobs"],
)  # fmt: skip
def test_allowed(url: str) -> None:
    assert AL.check_url(url).ok


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("javascript:alert(1)", "scheme_not_allowed"),
        ("data:text/html,x", "scheme_not_allowed"),
        ("file:///etc/passwd", "scheme_not_allowed"),
        ("about:blank", "scheme_not_allowed"),
        ("ftp://mock-app:8081/app/", "scheme_not_allowed"),
        ("/app/customers", "url_malformed"),
        ("//mock-app:8081/app/", "url_malformed"),
        ("", "url_malformed"),
        ("http://user:pw@mock-app:8081/app/", "url_malformed"),
        ("http://mock-app:8081@evil.test/app/", "url_malformed"),
        ("http://mock-app:8081\\@evil.test/app/", "url_malformed"),
        ("http://mock-app:8081/app/\x00", "url_malformed"),
        ("http://mock-app./app/", "url_malformed"),
        ("https://mock-app:8081/app/", "origin_not_allowed"),
        ("http://mock-app:8082/app/", "origin_not_allowed"),
        ("http://mock-app/app/", "origin_not_allowed"),
        ("http://evil.example/app/", "origin_not_allowed"),
        ("http://mock-app.evil.example:8081/app/", "origin_not_allowed"),
        ("http://xn--mock-app-9ya:8081/app/", "origin_not_allowed"),
        ("http://mock-app:8081/admin/invoices/1/send", "path_not_allowed"),
        ("http://mock-app:8081/billing/invoices/1/finalize", "path_not_allowed"),
        ("http://mock-app:8081/app", "path_not_allowed"),
        ("http://mock-app:8081/application/", "path_not_allowed"),
        ("http://mock-app:8081/app/../admin/x", "path_not_allowed"),
        ("http://mock-app:8081/app/%2e%2e/admin", "path_not_allowed"),
        ("http://mock-app:8081/app/%2E%2E%2Fadmin", "path_not_allowed"),
        ("http://mock-app:8081/app%2fcustomers", "path_not_allowed"),
        ("http://mock-app:8081/app/%252e%252e/admin", "path_not_allowed"),
        ("http://mock-app:8081/../app/", "path_not_allowed"),
        ("http://mock-app:99999/app/", "url_malformed"),
    ],
)
def test_rejected(url: str, code: str) -> None:
    res = AL.check_url(url)
    assert not res.ok
    assert res.code == code


def test_normalized_path_returned() -> None:
    assert AL.check_url("http://mock-app:8081/app/a/./b/../c").path == "/app/a/c"


def test_default_port_equivalence() -> None:
    al = Allowlist.build("http://mock-app", ["/app/"])
    assert al.check_url("http://mock-app:80/app/").ok


def test_bad_origin_rejected() -> None:
    for bad in ["ftp://x", "http://u@x", "http://x/path", "mock-app", "http://x?y"]:
        assert split_origin(bad) is None
    with pytest.raises(ValueError):
        Allowlist.build("http://mock-app:8081", ["/app"])


def test_path_allowed_for_network_guard() -> None:
    assert AL.path_allowed("/app/customers")
    assert not AL.path_allowed("/admin/x")
    assert not AL.path_allowed("/app/../admin")


@given(st.text(max_size=60))
def test_fuzz_path_never_escapes_prefix(tail: str) -> None:
    """Whatever follows the prefix, an accepted URL's normalised path stays under /app/."""
    res = AL.check_url("http://mock-app:8081/app/" + tail)
    if res.ok:
        assert res.path is not None
        assert res.path.startswith("/app/")
        assert ".." not in res.path.split("/")


@given(st.text(max_size=60))
def test_fuzz_normalize_path_no_dot_segments(raw: str) -> None:
    norm = normalize_path("/" + raw)
    if norm is not None:
        assert norm.startswith("/")
        assert ".." not in norm.split("/")
        assert "\\" not in norm


@given(st.text(alphabet="abc./%2e5Ff:@\\?#", max_size=40))
def test_fuzz_host_confusion_never_accepted(suffix: str) -> None:
    res = AL.check_url("http://evil.test" + suffix)
    assert not res.ok
