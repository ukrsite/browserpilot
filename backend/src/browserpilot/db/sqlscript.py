# ruff: noqa: E501
"""Run a multi-statement SQL script one statement at a time (migration helper).

asyncpg cannot prepare several commands at once and SQLAlchemy's `text()` would treat `:MI` in a
format string as a bind parameter, so migrations send each statement through `exec_driver_sql`.
The splitter understands single-quoted strings, dollar-quoted bodies (`$$` / `$tag$`) and comments.
"""

from __future__ import annotations

from collections.abc import Iterator


def split_statements(script: str) -> Iterator[str]:
    buf: list[str] = []
    i, n = 0, len(script)
    quote: str | None = None  # "'" or a dollar tag such as "$$" / "$body$"
    while i < n:
        c = script[i]
        if quote is None:
            if script.startswith("--", i):
                j = script.find("\n", i)
                j = n if j == -1 else j
                i = j
                continue
            if script.startswith("/*", i):
                j = script.find("*/", i + 2)
                i = n if j == -1 else j + 2
                continue
            if c == "'":
                quote = "'"
            elif c == "$":
                j = i + 1
                while j < n and (script[j].isalnum() or script[j] == "_"):
                    j += 1
                if j < n and script[j] == "$" and not (script[i + 1 : j][:1].isdigit()):
                    quote = script[i : j + 1]
                    buf.append(quote)
                    i = j + 1
                    continue
            elif c == ";":
                stmt = "".join(buf).strip()
                buf = []
                if stmt:
                    yield stmt
                i += 1
                continue
        elif quote == "'":
            if c == "'":
                if script.startswith("''", i):
                    buf.append("''")
                    i += 2
                    continue
                quote = None
        elif script.startswith(quote, i):
            buf.append(quote)
            i += len(quote)
            quote = None
            continue
        buf.append(c)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        yield tail


def run_script(bind, script: str) -> None:  # noqa: ANN001 - SQLAlchemy Connection
    for stmt in split_statements(script):
        bind.exec_driver_sql(stmt)
