from __future__ import annotations

from typing import TypeVar

from django.db import models

ConnectorT = TypeVar("ConnectorT", bound=models.Model)
