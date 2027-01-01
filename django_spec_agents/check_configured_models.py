from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from django.apps import AppConfig, apps
from django.core.checks import CheckMessage, Error
from django.db import models

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.routines.abstract_routine import AbstractRoutine
from django_spec_agents.skills.abstract_skill import AbstractSkill
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem


@dataclass(frozen=True)
class _GuardedBase:
    """An abstract model, and one thing each of its installed subclasses must bring."""

    base: type[models.Model]
    value: Callable[[Any], object]
    hint: str
    check_id: str
    brings: str = "policy"
    problem: str = ""


def _counts_budgets(model: type[AbstractWorkItem]) -> object:
    """`None` for a model that enforces budgets and has nowhere to count them."""
    queue, agents = model.work_queue(), model.named_agent_model()
    if queue is None or not queue.enforce_budget or agents is None:
        return True
    return agents.spend_store()


_GUARDED_BASES = (
    _GuardedBase(
        base=AbstractSkill,
        value=lambda model: model.skill_policy(),
        hint="Override skill_policy() on the model to return its SkillPolicy.",
        check_id="django_spec_agents.E001",
    ),
    _GuardedBase(
        base=AbstractRoutine,
        value=lambda model: model.routine_policy(),
        hint="Override routine_policy() on the model to return its RoutinePolicy.",
        check_id="django_spec_agents.E002",
    ),
    _GuardedBase(
        base=AbstractConnector,
        value=lambda model: model.connector_policy(),
        hint="Override connector_policy() on the model to return its ConnectorPolicy.",
        check_id="django_spec_agents.E003",
    ),
    _GuardedBase(
        base=AbstractWidget,
        value=lambda model: model.widget_policy(),
        hint="Override widget_policy() on the model to return its WidgetPolicy.",
        check_id="django_spec_agents.E004",
    ),
    _GuardedBase(
        base=AbstractNamedAgent,
        value=lambda model: model.agent_policy(),
        hint="Override agent_policy() on the model to return its NamedAgentPolicy.",
        check_id="django_spec_agents.E005",
    ),
    _GuardedBase(
        base=AbstractNamedAgent,
        value=lambda model: model.identity_resolver(),
        hint="Override identity_resolver() on the model to return its AgentIdentityResolver.",
        check_id="django_spec_agents.E006",
        brings="identity resolver",
    ),
    _GuardedBase(
        base=AbstractNamedAgent,
        value=lambda model: getattr(model, "steward", None),
        hint="Declare steward on the model, a foreign key to whoever answers for the agent. If the "
        "model has it as sponsor, the name before 0.83.0, rename the field with a RenameField "
        "migration: removing and adding it loses who answers for each agent.",
        check_id="django_spec_agents.E007",
        brings="steward",
    ),
    _GuardedBase(
        base=AbstractNamedAgent,
        value=lambda model: None if hasattr(model.agent_policy(), "sponsor_valid") else True,
        hint="Rename sponsor_valid on the policy to steward_valid. The old name is not asked, and "
        "every agent of the model is refused until it is gone.",
        check_id="django_spec_agents.E012",
        problem="has a policy with sponsor_valid, which is called steward_valid now",
    ),
    _GuardedBase(
        base=AbstractWorkItem,
        value=lambda model: model.named_agent_model(),
        hint="Override named_agent_model() on the model to return your AbstractNamedAgent model.",
        check_id="django_spec_agents.E008",
        brings="named agent model",
    ),
    _GuardedBase(
        base=AbstractWorkItem,
        value=lambda model: model.work_queue(),
        hint="Override work_queue() on the model to return its WorkQueue.",
        check_id="django_spec_agents.E009",
        brings="work queue",
    ),
    _GuardedBase(
        base=AbstractWorkItem,
        value=_counts_budgets,
        hint="Override spend_store() on its named agent model to return a store every worker "
        "shares, or leave enforce_budget off on its WorkQueue.",
        check_id="django_spec_agents.E011",
        brings="spend store to count the budgets it enforces",
    ),
)


def check_configured_models(
    app_configs: Sequence[AppConfig] | None = None, **kwargs: object
) -> list[CheckMessage]:
    """An `Error` per installed model of a guarded base for each thing it does not bring."""
    return [
        Error(
            f"{model._meta.label} "
            f"{row.problem or f'subclasses {row.base.__name__} and brings no {row.brings}'}.",
            hint=row.hint,
            obj=model,
            id=row.check_id,
        )
        for model in apps.get_models()
        for row in _GUARDED_BASES
        if issubclass(model, row.base) and row.value(model) is None
    ]
