from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.http import HttpRequest
from django.test import RequestFactory

from tests.connectors.testapp.models import DNS, PersonalAndTeamPolicy

PUBLIC = "93.184.216.34"


def request_as(user: Any) -> HttpRequest:
    request = RequestFactory().get("/")
    request.user = user
    return request


@pytest.fixture(autouse=True)
def dns() -> Iterator[dict[str, list[str]]]:
    DNS.clear()
    DNS["mcp.example.com"] = [PUBLIC]
    yield DNS
    DNS.clear()


@pytest.fixture
def policy() -> PersonalAndTeamPolicy:
    return PersonalAndTeamPolicy()


@pytest.fixture
def member(db: None) -> AbstractBaseUser:
    return get_user_model().objects.create_user(username="member")


@pytest.fixture
def other(db: None) -> AbstractBaseUser:
    return get_user_model().objects.create_user(username="other")
