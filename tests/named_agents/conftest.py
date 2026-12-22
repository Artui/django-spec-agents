from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth import get_user_model

from tests.named_agents.testapp.models import Bot, TeamAgent


@pytest.fixture
def sponsor(db: None) -> Any:
    return get_user_model().objects.create_user(username="sponsor", email="s@example.com")


@pytest.fixture
def ana(db: None) -> Any:
    return get_user_model().objects.create_user(username="ana")


@pytest.fixture
def bot(db: None) -> Bot:
    return Bot.objects.create(key="triage-bot")


@pytest.fixture
def triage(sponsor: Any, bot: Bot) -> TeamAgent:
    return TeamAgent.objects.create(
        handle="triage", agent_id="support", identity_key="triage-bot", sponsor=sponsor
    )
