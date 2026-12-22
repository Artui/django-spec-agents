from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django_service_specs import ActingFor, PrincipalUnavailable

from django_spec_agents import AgentDeps
from django_spec_agents.child_sessions.acting_chain import ActingChain
from django_spec_agents.named_agents.named_agent_principals import named_agent_principals
from tests.named_agents.conftest import ana, bot, sponsor, triage  # noqa: F401
from tests.named_agents.testapp.models import TeamAgent

pytestmark = pytest.mark.django_db(transaction=True)


async def _act(deps: AgentDeps, *chain: tuple[str, str]) -> AgentDeps:
    acting = ActingChain(chain, named_agent_principals(TeamAgent))
    await acting.for_run(SimpleNamespace(deps=deps))  # ty: ignore[invalid-argument-type]
    return deps


async def test_deps_that_already_act_as_links_of_the_chain_take_the_whole_chain(
    triage: Any,
    bot: Any,
    ana: Any,  # noqa: F811
) -> None:
    person = ("user", str(ana.pk))
    held = AgentDeps(user=ana, principal=ana, chain=(("user", ana.pk),))

    deps = await _act(held, ("agent", "triage"), person)

    assert (deps.principal, deps.chain) == (ActingFor((bot, ana)), (("agent", "triage"), person))


@pytest.mark.parametrize("named", [True, False])
async def test_a_principal_the_chain_leaves_out_is_never_dropped(
    triage: Any,
    ana: Any,
    sponsor: Any,
    named: bool,  # noqa: F811
) -> None:
    chain = (("user", sponsor.pk),) if named else ()
    held = AgentDeps(user=ana, principal=sponsor, chain=chain)

    with pytest.raises(PrincipalUnavailable, match="leaves out"):
        await _act(held, ("agent", "triage"), ("user", str(ana.pk)))


async def test_a_run_with_no_user_never_acts_as_a_stored_chain(triage: Any) -> None:  # noqa: F811
    for chain in ((("agent", "triage"), ("user", "1")), (("agent", "triage"),)):
        with pytest.raises(PrincipalUnavailable, match="Only the person"):
            await _act(AgentDeps(user=None), *chain)
