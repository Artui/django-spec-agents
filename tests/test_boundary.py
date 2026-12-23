from __future__ import annotations

import ast
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC_TOOLS = ROOT / "django_spec_agents" / "spec_tools"

# Settings modules, each run from a directory holding it alone. See
# ``_modules_after``.
HOST_ONLY = "host_only_settings"
HOST_ONLY_WITH_STORE = "host_only_store_settings"
HOST_ONLY_WITH_APP = "host_only_app_settings"

# What a bare root import must leave unloaded: the tool half, what only the
# ``[specs]`` and ``[mcp]`` extras install, Django REST Framework and drf-services,
# which no extra installs any more, and the run-loop test doubles, whose module
# says the root never imports them.
NOT_FROM_THE_ROOT = (
    "django_spec_agents.spec_tools",
    "django_spec_agents.testing",
    "rest_framework",
    "rest_framework_services",
    "django_service_specs",
    "django_spec_mcp",
)

# What ``spec_tools`` may import of the host: ``AgentDeps``, file reading, the vouch, its stamp.
SPEC_TOOLS_MAY_IMPORT = {
    "django_spec_agents.agent.types.agent_deps.AgentDeps",
    "django_spec_agents.AgentDeps",
    "django_spec_agents.agent.types.attachment_inline_config.AttachmentInlineConfig",
    "django_spec_agents.agent.utils.as_text",
    "django_spec_agents.agent.utils.attached_file",
    "django_spec_agents.agent.utils.call_again",
    "django_spec_agents.agent.utils.calling_repeats",
    "django_spec_agents.agent.utils.is_textual",
    "django_spec_agents.agent.utils.over_limit_note",
    "django_spec_agents.agent.utils.unread_note",
    "django_spec_agents.policy.failure.utils.vouch_for_the_caller",
    "django_spec_agents.types.agent_transport.AGENT_TRANSPORT",
}

STORE = "django_spec_agents.contrib.store"


def _is_or_under(name: str, package: str) -> bool:
    # Exact or dotted-prefix: a bare ``startswith`` would count ``rest_framework_services``.
    return name == package or name.startswith(f"{package}.")


def _modules_after(settings: str, script: str) -> set[str]:
    """Run ``script`` in a fresh interpreter under ``settings``; read its ``sys.modules``."""
    with tempfile.TemporaryDirectory() as directory:
        shutil.copy(ROOT / "tests" / f"{settings}.py", directory)
        env = {
            **{
                key: value
                for key, value in os.environ.items()
                if not key.startswith(("COV_CORE_", "COVERAGE_"))
            },
            "DJANGO_SETTINGS_MODULE": settings,
            "PYTHONPATH": directory,
        }
        result = subprocess.run(
            [sys.executable, "-c", f"{script}\n{_REPORT}"],
            cwd=directory,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout.splitlines()[-1])
    if os.environ.get("HOST_ONLY_INSTALL"):
        package, site_packages = report["package"], report["site_packages"]
        assert pathlib.Path(package).is_relative_to(site_packages), (package, site_packages)
    return set(report["modules"])


_REPORT = """
import json, sys, sysconfig
print(json.dumps({
    "modules": sorted(sys.modules),
    "package": sys.modules["django_spec_agents"].__file__,
    "site_packages": sysconfig.get_paths()["purelib"],
}))
"""

_BARE_ROOT_IMPORT = "import django_spec_agents\nimport django\ndjango.setup()"


@pytest.mark.parametrize("settings", [HOST_ONLY, HOST_ONLY_WITH_STORE])
def test_a_bare_root_import_loads_neither_spec_tools_nor_the_specs_extra(settings: str) -> None:
    modules = _modules_after(settings, _BARE_ROOT_IMPORT)

    # An empty offender list cannot come from a process that never imported the host.
    assert {"django_spec_agents", "django_spec_agents.agent"} <= modules
    loaded = sorted(p for p in NOT_FROM_THE_ROOT if any(_is_or_under(m, p) for m in modules))
    assert loaded == []


def test_the_opt_in_app_loads_skills_and_checks_and_nothing_an_extra_installs() -> None:
    modules = _modules_after(
        HOST_ONLY_WITH_APP,
        "import django\ndjango.setup()\n"
        "import django_spec_agents.skills\nimport django_spec_agents.checks\n"
        "import django_spec_agents.connectors\nimport django_spec_agents.named_agents\n"
        "import django_spec_agents.work_items\n"
        "import django_spec_agents.child_sessions.child_sessions_toolset\n"
        "import django_spec_agents.child_sessions.act_as_stored_chain",
    )

    assert {
        "django_spec_agents.named_agents.abstract_named_agent",
        "django_spec_agents.routines.authorize_firing",
        "django_spec_agents.work_items.abstract_work_item",
        "django_spec_agents.skills",
        "django_spec_agents.checks",
        "django_spec_agents.connectors.connector_toolsets",
    } <= modules
    loaded = sorted(p for p in NOT_FROM_THE_ROOT if any(_is_or_under(m, p) for m in modules))
    assert loaded == []
    assert not any(_is_or_under(m, "pydantic_ai_harness") for m in modules)
    assert not any(_is_or_under(m, p) for m in modules for p in ("fastmcp", "pydantic_ai.mcp"))


@pytest.mark.skipif(
    importlib.util.find_spec("django_service_specs") is None,
    reason="acting as a named agent needs the [specs] extra",
)
def test_acting_as_a_named_agent_needs_no_agent_users_app() -> None:
    # The settings list neither the package's opt-in user app nor this package's store.
    modules = _modules_after(
        HOST_ONLY,
        "import django\ndjango.setup()\n"
        "import django_spec_agents.named_agents.act_as_named_agent\n"
        "import django_spec_agents.named_agents.named_agent_principals",
    )

    assert "django_spec_agents.named_agents.resolve_named_agent" in modules
    assert [m for m in modules if _is_or_under(m, "django_spec_agents.contrib")] == []


def test_replaying_a_widgets_call_imports_with_no_extra_and_no_app_registry() -> None:
    modules = _modules_after(
        HOST_ONLY,
        "import django_spec_agents.widgets.apply_path_outcomes, "
        "django_spec_agents.widgets.replay_tool_call",
    )

    assert "django_spec_agents.widgets.utils" in modules
    kept_out = (
        *NOT_FROM_THE_ROOT,
        "django_spec_agents.connectors",
        "django_ag_ui",
        "fastmcp",
        "pydantic_ai.mcp",
    )
    assert [p for p in kept_out if any(_is_or_under(m, p) for m in modules)] == []


@pytest.mark.skipif(
    importlib.util.find_spec("django_service_specs") is None,
    reason="spec_tools needs the [specs] extra; the import scan below holds the rule without it",
)
def test_importing_spec_tools_loads_nothing_of_the_store() -> None:
    # The settings list no store app, so importing the store's models fails the import.
    modules = _modules_after(
        HOST_ONLY, "import django\ndjango.setup()\nimport django_spec_agents.spec_tools"
    )

    assert "django_spec_agents.spec_tools.spec_toolset" in modules
    assert sorted(m for m in modules if _is_or_under(m, STORE)) == []


@pytest.mark.skipif(
    importlib.util.find_spec("django_spec_mcp") is None,
    reason=(
        "the [mcp] bridge needs the [mcp] extra; the import scan below holds the rule without it"
    ),
)
def test_importing_the_mcp_bridge_loads_no_drf() -> None:
    # The ``[mcp]`` bridge imports without Django REST Framework or its services.
    modules = _modules_after(
        HOST_ONLY,
        "import django\ndjango.setup()\nfrom django_spec_agents.integrations.mcp import MCPToolset",
    )

    assert {"django_spec_agents.integrations.mcp", "django_spec_mcp"} <= modules
    assert sorted(m for m in modules if m.startswith("rest_framework")) == []


def _package_imports(source: str) -> list[str]:
    """Each name of this package ``source`` imports, anywhere in it, as a dotted path."""
    names: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"relative import at line {node.lineno}"
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return [name for name in names if _is_or_under(name, "django_spec_agents")]


def _host_imports(source: str) -> list[str]:
    """Each host name ``source`` imports: this package's, outside ``spec_tools``."""
    return [
        name
        for name in _package_imports(source)
        if not _is_or_under(name, "django_spec_agents.spec_tools")
    ]


def _spec_tools_files() -> list[pathlib.Path]:
    # Found on disk, never by importing ``spec_tools``, which cannot import on a host-only install.
    return sorted(SPEC_TOOLS.rglob("*.py"))


def test_the_scan_reads_every_spec_tools_module() -> None:
    files = {path.relative_to(SPEC_TOOLS).as_posix() for path in _spec_tools_files()}

    assert {"__init__.py", "spec_toolset.py", "spec_capability.py"} <= files


def test_spec_tools_imports_nothing_from_the_host_but_agent_deps_and_file_rendering() -> None:
    imported = {
        f"{path.relative_to(ROOT).as_posix()}: {name}"
        for path in _spec_tools_files()
        for name in _host_imports(path.read_text())
    }

    store = sorted(entry for entry in imported if _is_or_under(entry.split(": ")[1], STORE))
    assert store == [], "spec_tools imports the store"
    others = sorted(
        entry for entry in imported if entry.split(": ")[1] not in SPEC_TOOLS_MAY_IMPORT
    )
    assert others == []


def _imports_under(source: str, *packages: str) -> set[str]:
    """Each name ``source`` imports from any of ``packages``, as a dotted path."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return {name for name in names if any(_is_or_under(name, p) for p in packages)}


# ``spec_tools`` reads every spec through the kernel, so it imports nothing from
# Django REST Framework or drf-services.
_DRF = ("rest_framework", "rest_framework_services")


def _drf_imports() -> set[str]:
    return {
        f"{path.relative_to(SPEC_TOOLS).as_posix()}: {name}"
        for path in _spec_tools_files()
        for name in _imports_under(path.read_text(), *_DRF)
    }


def test_spec_tools_imports_neither_drf_nor_drf_services() -> None:
    """Pinned as an empty set: a new import of either package fails here."""
    assert _drf_imports() == set()


def test_spec_tools_imports_nothing_of_django_spec_mcp() -> None:
    """``spec_tools`` serves specs in process; an MCP server is the other route."""
    imported = {
        f"{path.relative_to(SPEC_TOOLS).as_posix()}: {name}"
        for path in _spec_tools_files()
        for name in _imports_under(path.read_text(), "django_spec_mcp")
    }
    assert imported == set()


# The ``[mcp]`` bridge, with the wording helpers it carries, imports nothing of
# DRF, drf-services or drf-mcp, eagerly or in a function body, so the bridge runs
# on an install with ``[mcp]`` and no DRF. The fresh-interpreter test above sees
# only what importing the bridge loads; this scan sees every import it writes.
_MCP_BRIDGE_FILES = ("integrations/mcp_toolset.py", "integrations/utils.py")


@pytest.mark.parametrize("path", _MCP_BRIDGE_FILES)
def test_the_mcp_bridge_imports_nothing_of_drf(path: str) -> None:
    source = (ROOT / "django_spec_agents" / path).read_text()
    assert _imports_under(source, *_DRF, "rest_framework_mcp") == set()


def test_the_drf_scan_sees_a_guarded_import() -> None:
    source = "def f():\n    from rest_framework_services.types import QueryParam\n"

    assert _imports_under(source, *_DRF) == {"rest_framework_services.types.QueryParam"}


@pytest.mark.parametrize(
    "source",
    [
        "from django_spec_agents.contrib.store.models import StoredConversation",
        "from django_spec_agents.contrib import store",
        "import django_spec_agents.contrib.store.models",
        "def f():\n    from django_spec_agents.contrib.store.models import StoredRun\n",
        "if True:\n    import django_spec_agents.contrib.store\n",
    ],
    ids=["from-leaf", "from-package", "import", "function-local", "guarded"],
)
def test_the_scan_sees_each_way_of_importing_the_store(source: str) -> None:
    # The scan must see each import form, including those inside functions and blocks.
    assert any(_is_or_under(name, STORE) for name in _host_imports(source))


def test_the_scan_allows_agent_deps_and_names_any_other_host_import() -> None:
    source = (
        "from django_spec_agents.agent.types.agent_deps import AgentDeps\n"
        "from django_spec_agents import AgentDeps\n"
        "from django_spec_agents.spec_tools.spec_toolset import SpecToolset\n"
        "from django_spec_agents.registry.tool_registry import ToolRegistry\n"
    )

    assert [n for n in _host_imports(source) if n not in SPEC_TOOLS_MAY_IMPORT] == [
        "django_spec_agents.registry.tool_registry.ToolRegistry"
    ]


PACKAGE = ROOT / "django_spec_agents"

# The one host module that reaches the tool half, through a function-local import
# under the optional-dependency exception, so loading it never loads the half.
MAY_IMPORT_SPEC_TOOLS = {"django_spec_agents/integrations/build_spec_capability.py"}


def _host_files() -> list[pathlib.Path]:
    return sorted(path for path in PACKAGE.rglob("*.py") if SPEC_TOOLS not in path.parents)


def test_the_host_reaches_spec_tools_in_one_module_and_testing_in_none() -> None:
    # The fresh-interpreter test misses an import inside a host function run later.
    files = {path.relative_to(ROOT).as_posix(): path for path in _host_files()}
    assert {"django_spec_agents/__init__.py", *MAY_IMPORT_SPEC_TOOLS} <= files.keys()

    imported = [
        (relative, name)
        for relative, path in files.items()
        for name in _package_imports(path.read_text())
    ]

    spec_tools = sorted(
        f"{relative}: {name}"
        for relative, name in imported
        if _is_or_under(name, "django_spec_agents.spec_tools")
        and relative not in MAY_IMPORT_SPEC_TOOLS
    )
    assert spec_tools == [], "a host module imports spec_tools"
    testing = sorted(
        f"{relative}: {name}"
        for relative, name in imported
        if _is_or_under(name, "django_spec_agents.testing")
    )
    assert testing == [], "a host module imports testing"
    assert (
        "django_spec_agents/integrations/build_spec_capability.py",
        "django_spec_agents.spec_tools.SpecCapability",
    ) in imported
