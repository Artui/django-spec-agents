from __future__ import annotations

from typing import TypeAlias

import httpx2

Credential: TypeAlias = httpx2.Auth | str
