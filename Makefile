.PHONY: help init test tool-schemas recipe-fixtures recipe-fixtures-check test-host-only lint lint-fix format format-check type-check deps-bump docs-serve docs-build release-bump release-publish release-publish-prepare release-publish-finalize release-check-branch

help:
	@echo "Available targets:"
	@echo "  init             Sync deps (all groups) and install pre-commit hooks"
	@echo "  test             Run pytest with coverage (100% required)"
	@echo "  tool-schemas     Rewrite the tool-schema dumps (get_tools and the registry's)"
	@echo "  recipe-fixtures  Rewrite the recipe fixtures' answers with jsonata-js (needs node)"
	@echo "  recipe-fixtures-check  Fail when rewriting them changes a file"
	@echo "  test-host-only   Run the boundary tests on an install with no extra"
	@echo "  lint             Run ruff check + ty check"
	@echo "  lint-fix         Auto-fix lint issues with ruff"
	@echo "  format           Format with ruff"
	@echo "  format-check     Verify formatting"
	@echo "  type-check       Run ty over the package"
	@echo "  deps-bump        Upgrade pinned dependencies"
	@echo "  docs-serve       Live-reload docs at http://localhost:8000 (needs mkdocs.yml)"
	@echo "  docs-build       Build docs into ./site (strict — fails on broken links)"
	@echo "  release-bump     Bump version files + CHANGELOG. Usage: make release-bump VERSION=X.Y.Z"
	@echo "  release-publish  prepare → uv publish → finalize (workstation release)"
	@echo "  release-publish-prepare   Run by release.yml on push to main (no-op unless bumped)"
	@echo "  release-publish-finalize  Tag vX.Y.Z + create GitHub Release after PyPI publish"
	@echo "  release-check-branch      Check a release PR's bump. Usage: RELEASE_BRANCH=release/X.Y.Z[-suffix] make release-check-branch"

init:
	uv sync --all-groups
	uv run pre-commit install

test:
	uv run pytest

# Rewrites the checked-in dumps instead of diffing them: the get_tools dump and
# the registry's, one producer each. Their tests only, so --no-cov: the coverage
# gate is for the whole suite.
tool-schemas:
	TOOL_SCHEMAS_WRITE=1 uv run pytest -q --no-cov tests/spec_tools/test_tool_schemas.py tests/registry/test_tool_schemas.py

# jsonata-js is the language's reference implementation, so it writes the answers the
# Python evaluator is held to. Installed under build/ from the lock, which pins it.
RECIPE_FIXTURES_DIR := build/recipe-fixtures

recipe-fixtures:
	mkdir -p $(RECIPE_FIXTURES_DIR)
	cp scripts/recipe-fixtures/package.json scripts/recipe-fixtures/package-lock.json $(RECIPE_FIXTURES_DIR)
	npm ci --prefix $(RECIPE_FIXTURES_DIR) --ignore-scripts --no-audit --no-fund --silent
	node scripts/recipe-fixtures/generate.mjs $(RECIPE_FIXTURES_DIR) tests/fixtures/recipe/*.json

recipe-fixtures-check: recipe-fixtures
	git diff --exit-code -- tests/fixtures/recipe

# The package with no extra, the install django-admin-agent ships, in a venv of
# its own: ``uv run`` would sync the dev group, which brings every extra's
# packages. Only pytest joins it, not pytest-django, whose plugin would load the
# suite's settings, and the store and spec test apps this install runs without. So the run takes no coverage
# gate, ``addopts`` being where ``--cov`` lives, and the ini's Django and asyncio
# keys are unknown to it, which is expected rather than a warning to read.
HOST_ONLY_VENV := build/host-only-venv

test-host-only:
	uv venv --clear --quiet --python 3.13 $(HOST_ONLY_VENV)
	uv pip install --quiet --python $(HOST_ONLY_VENV)/bin/python . pytest
	$(HOST_ONLY_VENV)/bin/python -c "import importlib.util, sys; found = [m for m in ('rest_framework', 'rest_framework_services', 'django_service_specs', 'django_spec_mcp') if importlib.util.find_spec(m)]; sys.exit(f'not a host-only install: {found}' if found else 0)"
	HOST_ONLY_INSTALL=1 $(HOST_ONLY_VENV)/bin/python -m pytest -q -p no:cacheprovider -o addopts="" \
		-W ignore::pytest.PytestConfigWarning tests/test_boundary.py

lint:
	uv run ruff check .
	uv run ty check django_spec_agents

lint-fix:
	uv run ruff check --fix .

format:
	uv run ruff format .

format-check:
	uv run ruff format --check --diff .

type-check:
	uv run ty check django_spec_agents

deps-bump:
	uvx uv-upx upgrade run --profile with_pinned

docs-serve:
	uv run --group docs mkdocs serve

docs-build:
	uv run --group docs mkdocs build --strict

release-bump:
	@if [ -z "$(VERSION)" ]; then \
		echo "Usage: make release-bump VERSION=X.Y.Z"; exit 1; \
	fi
	uvx bump-my-version bump --new-version "$(VERSION)" patch
	@echo ""
	@echo "Bumped to $(VERSION). Edit CHANGELOG.md to fill the new section,"
	@echo "review with 'git diff', then run 'make release-publish'."

# Release pipeline. Version lives in django_spec_agents/version.py
# (pyproject pulls it in via [tool.hatch.version] dynamic).
RELEASE_PACKAGE_NAME := django-spec-agents
RELEASE_VERSION_FILES := django_spec_agents/version.py|^__version__[^=]*= *

release-publish:
	@PACKAGE_NAME='$(RELEASE_PACKAGE_NAME)' \
	VERSION_FILES="$$(printf '$(RELEASE_VERSION_FILES)')" \
		bash scripts/release-publish.sh all

release-publish-prepare:
	@PACKAGE_NAME='$(RELEASE_PACKAGE_NAME)' \
	VERSION_FILES="$$(printf '$(RELEASE_VERSION_FILES)')" \
		bash scripts/release-publish.sh prepare

release-publish-finalize:
	@PACKAGE_NAME='$(RELEASE_PACKAGE_NAME)' \
	VERSION_FILES="$$(printf '$(RELEASE_VERSION_FILES)')" \
		bash scripts/release-publish.sh finalize

# The branch reaches the script through RELEASE_BRANCH in the environment, never
# spliced into this recipe: a ref name may hold quotes, `$` or backticks.
release-check-branch:
	@PACKAGE_NAME='$(RELEASE_PACKAGE_NAME)' \
	VERSION_FILES="$$(printf '$(RELEASE_VERSION_FILES)')" \
		bash scripts/release-publish.sh check-branch
