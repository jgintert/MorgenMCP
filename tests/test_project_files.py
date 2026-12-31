"""Tests for what the repository's own files promise: pyproject.toml and the README."""

import ast
import os
import re
import subprocess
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
        # fastmcp 3.4 ships its code in fastmcp-slim; the declared fastmcp distribution
        # is an empty wrapper that pins it at the same version.
        slim_of = {"fastmcp-slim": "fastmcp"}
        undeclared = {
            name
            for name in _third_party_imports()
            if not declared
            & {
                slim_of.get(_normalize(d), _normalize(d))
                for d in providers.get(name, [])
            }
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


class TestReadme:
    def test_environment_setup_gives_the_server_its_key(self, tmp_path):
        """Following the README's setup must leave the server able to find its key.

        The README's commands run as written, except that a check stands in for the
        command that starts the server. The check imports the server too, since that
        is where a .env would be loaded if anything loaded one.
        """
        readme = (ROOT / "README.md").read_text()
        section = readme.split("### Environment Setup")[1].split("\n### ")[0]
        commands = "".join(re.findall(r"```bash\n(.*?)```", section, re.DOTALL))
        assert "uv run morgenmcp" in commands
        check = (
            f'"{sys.executable}" -c "from morgenmcp.server import mcp; '
            'from morgenmcp.client import get_client; get_client()"'
        )
        env = {k: v for k, v in os.environ.items() if k != "MORGEN_API_KEY"}
        env["PYTHONPATH"] = str(ROOT)

        result = subprocess.run(
            ["bash", "-euc", commands.replace("uv run morgenmcp", check)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0, result.stderr
