"""Tests for what the repository's own files promise: pyproject.toml and the README."""

import ast
import re
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())


def _normalize(distribution: str) -> str:
    return re.sub(r"[-_.]+", "-", distribution).lower()


def _third_party_imports() -> set[str]:
    """Top-level names imported anywhere in morgenmcp/, function bodies included."""
    names: set[str] = set()
    for path in (ROOT / "morgenmcp").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
    return names - set(sys.stdlib_module_names) - {"morgenmcp"}


class TestDependencies:
    def test_every_imported_package_is_declared(self):
        """A package that arrives only through fastmcp leaves when fastmcp drops it.

        The store's import is inside the lifespan, so that would surface at startup
        on a running server, not at build or install time.
        """
        declared = set()
        for requirement in _pyproject()["project"]["dependencies"]:
            name = re.match(r"[A-Za-z0-9._-]+", requirement)
            assert name, requirement
            declared.add(_normalize(name.group()))

        providers = packages_distributions()
        undeclared = {
            name
            for name in _third_party_imports()
            if not declared & {_normalize(d) for d in providers.get(name, [])}
        }

        assert undeclared == set()


class TestBuildBackend:
    def test_every_build_requirement_is_an_exact_pin(self):
        """Build requirements sit outside uv.lock, so only an exact pin holds them.

        With no [build-system] table, or an open range, installing the project fetches
        whatever backend is newest that day.
        """
        requires = _pyproject().get("build-system", {}).get("requires", [])

        assert requires, "pyproject.toml declares no build backend"
        for requirement in requires:
            assert re.fullmatch(r"[A-Za-z0-9._-]+==\d[\w.]*", requirement), requirement
