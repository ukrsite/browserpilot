"""Auto-loads tests/fixtures/plugins/*.py (implementation supplies the plugins)."""
import pkgutil
from pathlib import Path

_dir = Path(__file__).parent / "fixtures" / "plugins"
pytest_plugins = [f"tests.fixtures.plugins.{m.name}" for m in pkgutil.iter_modules([str(_dir)])]
