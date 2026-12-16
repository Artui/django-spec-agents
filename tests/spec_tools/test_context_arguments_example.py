from __future__ import annotations

import pytest
from django.contrib.auth.models import Group, User
from pydantic_ai.exceptions import ToolFailed

from docs.examples.context_arguments import toolset
from tests.spec_tools.test_spec_toolset import _input_schema_of, ctx_for


def test_the_model_is_asked_for_the_group() -> None:
    assert _input_schema_of(toolset, "members")["required"] == ["group"]


@pytest.mark.django_db(transaction=True)
async def test_it_reads_the_members_of_a_group_the_user_is_in() -> None:
    mine, other = [await Group.objects.acreate(name=name) for name in ("mine", "other")]
    user = await User.objects.acreate(username="ada")
    await user.groups.aadd(mine)

    answer = await toolset.call_tool("members", {"group": mine.pk}, ctx_for(user), None)

    assert answer["items"] == [{"username": "ada"}]
    with pytest.raises(ToolFailed, match="^not found$"):
        await toolset.call_tool("members", {"group": other.pk}, ctx_for(user), None)
