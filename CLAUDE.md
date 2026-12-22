# django-spec-agents

Pydantic-AI agents for Django, in two halves under one import path. **The host** is the root
and every subpackage but `spec_tools`: an `AgentConfig` in, a built `pydantic_ai.Agent` out,
with the stores, policies, routines, child sessions and named agents around it. It needs
Django and `pydantic-ai-slim` only. **`spec_tools`**, the `[specs]` extra, serves
`django-service-specs` specs (the kernel's) as tools in process.

A spec's fields, its checks, its dispatch and its refusals are the kernel's. Change them there,
not here. How an answer reaches a peer (a view, a stream encoder, a wire format, `.urls`) is a
transport's, such as django-ag-ui's. The store protocols and their models are here, since every
transport shares them; the HTTP views over them are not.

## Commands

- What CI checks, except the version matrix, the lowest declared versions, the store upgrade on
  PostgreSQL and the scan of the history for secrets:
  `make lint format-check test test-host-only docs-build && uv run pre-commit run --all-files`
- One test file: `uv run pytest tests/routines/test_due_routines.py --no-cov`. Without `--no-cov`
  it fails the 100% coverage gate, which counts the whole package.
- `make tool-schemas` rewrites the two pinned dumps of tool definitions (see Tests).

Style, layering, comment length and the like are checks, in `pyproject.toml` and
`.pre-commit-config.yaml`; their messages say what to do.

## Boundaries

- **The host reads no Django setting of its own.** A transport reads its own namespace and
  passes an `AgentConfig`, so two transports never compete for a key. A new value goes on
  `AgentConfig`. The one exception is `STORAGES["django_pydantic_agent_attachments"]`: a
  `FileField` binds its storage when the class is built, before any config exists.
- **A collaborator is passed as an object, never as a dotted path**: no `import_string` here.
- **The root never imports `spec_tools`, `testing`, or what only an extra installs.** An install
  with no extra would fail at import. The host reaches `spec_tools` in one function,
  `build_spec_capability`.
- **A module that imports the kernel or django-spec-mcp at its top is imported by its leaf path
  only**, and its package's `__init__` leaves it out: `headless/run_headless.py`,
  `routines/run_agent_spec.py`, `integrations/mcp_toolset.py`, and modules of `named_agents/` and
  `work_items/`. django-spec-mcp also needs a ready app registry to import.
- **`spec_tools` imports from the host only what `SPEC_TOOLS_MAY_IMPORT` lists**, in
  `tests/test_boundary.py`, and never the store. It reads the acting user off
  `ctx.deps.principal`, else `ctx.deps.user`, so a project's own deps type works.
- **No extra installs DRF**, and neither `spec_tools` nor the `[mcp]` bridge imports it.
- An empty `__init__.py` in `integrations/`, `headless/`, `widgets/` or `widgets/actions/` is on
  purpose. In `integrations/` a re-export of `build_spec_capability` would hide the submodule of
  the same name, which django-ag-ui patches. In `widgets/actions/` it would close an import cycle
  with `AbstractWidget`.
- `persistence` and `connectors` learn the acting agent from `utils.acting_agent`, not from
  `named_agents`, whose package defines a model.
- **`widgets/recipe/recipe_child.py` is run by path, in a limited child process.** It imports
  nothing from this package, and it is the one place that imports `jsonata`. No recipe is
  evaluated in the web process. Its file name is part of how it is launched.

## Names a consumer holds

- A module that only re-exports, such as `registry/decorator.py` or `checks.py`, is an old public
  path. Keep it, and import from the new module inside the package.
- `tests/test_consumer_paths.py` lists the paths django-ag-ui imports, and
  `tests/test_kept_spellings.py` the values that live outside this repository: a storage alias, a
  session key, logger names, an upload prefix. They keep the old package's spelling, and a change
  to one breaks a project with no error.
- The store's app label is `django_spec_agents_store`. Its `0001_initial` also renames the tables
  of the package it replaced; no other migration should derive a name from the old label.

## Style no check holds

- Types apart from functionality: a dataclass, protocol or enum goes in the `types/` beside the
  code that uses it.
- A dataclass rather than a `dict[str, Any]`, which is for data about to be serialised.
- `Any` only where Django's or pydantic-ai's own type is `Any`.
- Every parameter and return of a registered tool is typed: its schema is derived from them.
- No mutable state at module level (a registry, a "warned once" flag). A memo of
  what is display only or packaged is fine, as `agent/build_tool_catalog.py` keeps while a spec
  lives; its docstring says what goes stale.
- A helper shared by a few modules of one package goes in its `utils.py`.
- `TypeVar` and `Generic`, not PEP 695 syntax: Python 3.11 is supported.

## Tests

- **A tool's advertised definition is an API for deployed agents**, so both producers are pinned:
  `get_tools` in `tests/spec_tools/tool_schemas.json`, and the registry in
  `tests/registry/tool_schemas.json`. Run `make tool-schemas` and commit the diff with the change
  that caused it. A schema feature that is new gets a tool in that suite.
- When a dump changes because the kernel or pydantic-ai changed its output, raise that floor in
  the same PR: the lowest-versions job and the newest one would otherwise need different dumps.
- A store that writes through `sync_to_async` needs `django_db(transaction=True)`.
- An import boundary is checked in a fresh interpreter: the suite's own has already imported
  every extra.
- When several checks can refuse the same input, choose one that only the check under test
  refuses, and assert its message. Coverage sees `if a and b` as one branch: test each condition.

## Releases

- A merge to `main` publishes only when the version in `version.py` has no tag yet. A release is
  a PR from `release/X.Y.Z` that includes `make release-bump VERSION=X.Y.Z`.
- If a step of the release job fails, re-run the job, whichever step it was. Do not push the tag
  by hand: it stands for a finished upload, so the re-run would never make one.
- When you raise a floor in `pyproject.toml`, add the reason to the comment beside it.
- PyPI trusts the workflow file `release.yml` and the environment `pypi` by name. Renaming either
  breaks the next release, and no check fails first for the environment.
