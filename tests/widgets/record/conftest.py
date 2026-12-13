from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser


@pytest.fixture
def member(db: None) -> AbstractBaseUser:
    return get_user_model().objects.create_user(username="member")


@pytest.fixture
def other(db: None) -> AbstractBaseUser:
    return get_user_model().objects.create_user(username="other")


@pytest.fixture
def admin(db: None) -> AbstractBaseUser:
    return get_user_model().objects.create_user(username="admin", is_staff=True)
