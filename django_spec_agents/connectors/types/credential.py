from __future__ import annotations

from typing import TypeAlias

import httpx2

from django_spec_agents.connectors.types.token_pair import TokenPair

Credential: TypeAlias = httpx2.Auth | str | TokenPair
