from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from django_spec_agents import AgentDeps

_CHAIN = (("agent", "triage"), ("user", "1"))
_LINKED = SimpleNamespace(chain=("bot", "ana"))


def test_a_chain_with_no_principal_is_refused() -> None:
    with pytest.raises(ValueError, match="chain with no principal"):
        AgentDeps(user="ana", chain=_CHAIN)


def test_a_principal_with_links_and_no_chain_is_refused() -> None:
    with pytest.raises(ValueError, match="links with no chain"):
        AgentDeps(user="ana", principal=_LINKED)


@pytest.mark.parametrize(
    ("principal", "chain"),
    [(None, ()), ("staff", ()), (_LINKED, _CHAIN), ("bot", _CHAIN[:1])],
    ids=["neither", "a-lone-principal", "both", "the-agent-alone"],
)
def test_the_other_shapes_are_built(principal: Any, chain: Any) -> None:
    deps = AgentDeps(user="ana", principal=principal, chain=chain)

    assert (deps.principal, deps.chain) == (principal, chain)


def test_an_impersonation_whose_actor_is_the_user_is_built() -> None:
    principal = SimpleNamespace(actor="staff", subject="ana")

    assert AgentDeps(user="staff", principal=principal).principal is principal


@pytest.mark.parametrize("user", ["ana", "someone", None], ids=["subject", "other", "nobody"])
def test_an_impersonation_beside_any_other_user_is_refused(user: Any) -> None:
    with pytest.raises(ValueError, match="whose actor is not their user"):
        AgentDeps(user=user, principal=SimpleNamespace(actor="staff", subject="ana"))


def test_an_impersonation_is_no_chain() -> None:
    principal = SimpleNamespace(actor="staff", subject="ana")

    with pytest.raises(ValueError, match="no link of a chain"):
        AgentDeps(user="staff", principal=principal, chain=(("user", "1"),))


@pytest.mark.parametrize("missing", ["actor", "subject"])
def test_a_principal_with_one_of_the_two_people_is_no_impersonation(missing: str) -> None:
    principal = SimpleNamespace(**({"actor": "staff", "subject": "ana"} | {missing: None}))

    assert AgentDeps(user="someone", principal=principal).principal is principal
