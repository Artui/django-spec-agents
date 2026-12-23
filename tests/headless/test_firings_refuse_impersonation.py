from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django_service_specs import (
    Impersonating,
    InvalidArguments,
    NotPermitted,
    ServiceSpec,
    build_call_context,
    check_call,
)

from django_spec_agents.headless.run_headless import run_headless
from django_spec_agents.routines.run_agent_spec import run_agent_spec
from django_spec_agents.work_items.run_work_item import run_work_item
from tests import impersonation_policy
from tests.named_agents.testapp.models import TeamWork
from tests.routines.testapp.models import TeamRoutine
from tests.spec_tools.kernel_specs import allow

SPECS: dict[str, Callable[[], ServiceSpec]] = {
    "routine": lambda: run_agent_spec(TeamRoutine, _RUNNER, timeout=1.0),
    "work-item": lambda: run_work_item(TeamWork, _RUNNER, timeout=1.0),
    "headless": lambda: run_headless(_RUNNER, permissions=allow()),
}
_RUNNER: Any = object()


@pytest.mark.django_db
@pytest.mark.parametrize("kind", SPECS)
def test_a_firing_refuses_an_impersonated_caller(
    kind: str, settings: Any, monkeypatch: Any
) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.impersonation_policy.may_impersonate"
    staff, ana = (get_user_model().objects.create_user(username=name) for name in ("staff", "ana"))
    monkeypatch.setattr(impersonation_policy, "ALLOWED", {(staff.pk, ana.pk)})
    spec = replace(SPECS[kind](), permissions=allow())
    asked: Any = {
        "principal": Impersonating(staff, ana),
        "arguments": {},
        "call_context": build_call_context("task", base={"carried": {}}),
    }

    with pytest.raises(NotPermitted):
        check_call(spec, **asked)
    with pytest.raises(InvalidArguments):
        check_call(replace(spec, allow_impersonation=True), **asked)
