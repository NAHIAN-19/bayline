"""Hard rule 1 and 2: the domain core is pure Python. No Django/DRF/Channels/DB, no clock, no randomness."""

import ast
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.domain

DOMAIN = Path(__file__).resolve().parents[2] / "domain"
FORBIDDEN_MODULES = {"random", "time", "secrets", "uuid", "os", "socket", "threading", "asyncio", "logging"}
FORBIDDEN_CALLS = {"now", "utcnow", "today", "time", "sleep", "random", "uuid4"}


def _files():
    return sorted(p for p in DOMAIN.glob("*.py"))


@pytest.mark.parametrize("path", _files(), ids=lambda p: p.name)
def test_domain_modules_import_only_the_standard_library_and_each_other(path):
    for node in ast.walk(ast.parse(path.read_text())):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or ""]
        for name in names:
            top = name.split(".")[0]
            assert top in sys.stdlib_module_names, f"{path.name} imports non-stdlib module {name!r}"
            assert top not in FORBIDDEN_MODULES, f"{path.name} imports {name!r} (clock/randomness/I/O is not allowed)"


@pytest.mark.parametrize("path", _files(), ids=lambda p: p.name)
def test_domain_modules_never_read_the_clock_or_generate_randomness(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in FORBIDDEN_CALLS:
            raise AssertionError(
                f"{path.name}:{node.lineno} calls .{node.func.attr}(): time must be passed in as `now`"
            )
