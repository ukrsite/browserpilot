"""Static check: the Makefile's `up-test:` recipe pre-creates reports/barriers (CI fix).

docker-compose.test.yml bind-mounts ./reports/barriers. On Linux CI runners Docker
auto-creates a missing mount parent as root-owned, which breaks later host-side report
writers. The fix is a `mkdir -p reports/barriers` recipe line placed BEFORE the compose
bring-up line inside the `up-test:` target. This test parses Makefile text only — no
docker, no side effects — and is scoped to the up-test recipe block: no other target is
required to carry the mkdir.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
MAKEFILE = ROOT / "Makefile"

# `mkdir -p reports/barriers`, optionally prefixed with a make echo-suppressing '@'.
MKDIR_RE = re.compile(r"^(?:@\s*)?mkdir\s+-p\s+reports/barriers\b")
# The compose bring-up line of the up-test recipe.
COMPOSE_UP_RE = re.compile(r"\bup\s+-d\s+--build\s+--wait\b")


def up_test_recipe() -> list[str]:
    """Recipe lines (tab-indented body) of the `up-test:` target, in file order.

    Collection stops at the first non-indented, non-blank line after the target — i.e.
    the next target or comment — so the block is exactly up-test's, nothing else's.
    """
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    recipe: list[str] = []
    in_target = False
    for line in lines:
        if re.match(r"^up-test\s*(?::[^=]|:)", line):
            in_target = True
            continue
        if not in_target:
            continue
        if line.strip() == "" or line.startswith(("\t", "    ")):
            if line.strip():
                recipe.append(line.strip())
            continue
        # first unindented content line ends the recipe
        break
    assert recipe, "up-test: target has no recipe lines — parser or Makefile structure changed"
    return recipe


def test_up_test_recipe_has_mkdir_barriers() -> None:
    assert any(MKDIR_RE.match(ln) for ln in up_test_recipe()), (
        "up-test: recipe must contain a `mkdir -p reports/barriers` line "
        f"(found: {up_test_recipe()!r})"
    )


def test_mkdir_barriers_precedes_compose_up() -> None:
    recipe = up_test_recipe()
    up_indexes = [i for i, ln in enumerate(recipe) if COMPOSE_UP_RE.search(ln)]
    assert up_indexes, f"up-test: recipe must still contain the compose bring-up line {recipe!r}"
    mkdir_indexes = [i for i, ln in enumerate(recipe) if MKDIR_RE.match(ln)]
    assert mkdir_indexes, "no `mkdir -p reports/barriers` line to order (see companion test)"
    assert mkdir_indexes[0] < up_indexes[0], (
        "the mkdir line must appear BEFORE the compose bring-up line "
        f"(mkdir at {mkdir_indexes[0]}, bring-up at {up_indexes[0]} in {recipe!r})"
    )


def test_recipe_block_is_scoped_to_up_test() -> None:
    # Parser guard: the extracted block is up-test's alone — if this ever picks up the
    # neighboring `down:` recipe, the ordering assertions above would be meaningless.
    recipe = up_test_recipe()
    assert not any("down" in ln and "-v" in ln for ln in recipe), (
        f"parser leaked beyond up-test's recipe: {recipe!r}"
    )
