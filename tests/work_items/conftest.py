from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.work_items import WorkQueue
from django_spec_agents.work_items.run_work_item import run_work_item
from tests.headless.task_worker import TaskWorker
from tests.named_agents.conftest import ana, bot, sponsor, triage  # noqa: F401
from tests.named_agents.testapp.models import ASKED, CLOSED, QUEUES, TeamAgent, TeamWork
from tests.work_items.runner import StoreRunner, named

SAYS_DONE = FunctionModel(lambda *_: ModelResponse([TextPart("done")]))


@pytest.fixture
def runner(db: None) -> StoreRunner:
    return StoreRunner({"support": (SAYS_DONE, ()), "research": (SAYS_DONE, ())})


@pytest.fixture
def worker(runner: StoreRunner) -> Iterator[TaskWorker]:
    spec = run_work_item(TeamWork, runner, timeout=30.0, queue=DefaultInboundQueue())
    made = TaskWorker({"work": spec}, lambda: datetime(2026, 12, 22, tzinfo=UTC))
    QUEUES["team"] = WorkQueue(made, "work")
    yield made
    QUEUES.clear()
    ASKED.clear()
    CLOSED.clear()


@pytest.fixture
def research(sponsor: Any) -> TeamAgent:  # noqa: F811
    return named("research", sponsor)
