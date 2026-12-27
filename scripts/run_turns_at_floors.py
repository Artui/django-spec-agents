from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
import tomllib
from importlib.metadata import version
from pathlib import Path

import django
from django.conf import settings
from django.core.management import call_command
from django.test import RequestFactory
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_spec_agents import AgentConfig, AgentDeps, Conversation, ToolRegistry, build_agent, tool

_PLAIN, _TOOL = "say hello", "double four"
# httpx2, which slim requires, needs anyio 4.10, so the declared 4.7 cannot be installed.
_NOT_AT_ITS_FLOOR = {"anyio"}


def _check_the_floors() -> None:
    """Exit unless each dependency is at its declared floor, where ``2.69`` means ``2.69.0``."""
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    wrong = []
    for entry in tomllib.loads(pyproject.read_text())["project"]["dependencies"]:
        found = re.match(r"([\w.-]+)(?:\[[^\]]*\])?>=([\d.]+)", entry)
        assert found, f"no floor to check in {entry!r}"
        name, floor = found[1], found[2]
        if name in _NOT_AT_ITS_FLOOR:
            continue
        installed = version(name)
        print(f"{name} {installed}, declared floor {floor}")
        if re.sub(r"(\.0)+$", "", installed) != re.sub(r"(\.0)+$", "", floor):
            wrong.append(name)
    if wrong:
        sys.exit(f"FAILED: not installed at the declared floor: {', '.join(wrong)}")


def _model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """Answer in words, after calling the tool when the prompt asks for it."""
    parts = [part for message in messages for part in message.parts]
    returned = [part.content for part in parts if isinstance(part, ToolReturnPart)]
    prompt = next(part.content for part in parts if isinstance(part, UserPromptPart))
    if prompt == _TOOL and not returned:
        return ModelResponse(parts=[ToolCallPart("double", {"n": 4}, "c1")])
    return ModelResponse(parts=[TextPart(f"answered {returned}")])


async def _run() -> None:
    # These reach models, so they wait for ``django.setup()``.
    from django.contrib.auth import get_user_model  # noqa: PLC0415 - needs the app registry

    from django_spec_agents.contrib.store.default_conversation_store import (  # noqa: PLC0415
        DefaultConversationStore,
    )

    user = await get_user_model().objects.acreate(username="floor")
    registry = ToolRegistry()

    @tool(registry)
    def double(n: int) -> int:
        """Double a number."""
        return n * 2

    agent = build_agent(registry, AgentConfig(model=FunctionModel(_model)))

    plain = await agent.run(_PLAIN, deps=AgentDeps(user=user))
    assert plain.output == "answered []", plain.output
    print("RAN a plain answer")

    called = await agent.run(_TOOL, deps=AgentDeps(user=user))
    assert called.output == "answered [8]", called.output
    print("RAN a tool call")

    request = RequestFactory().get("/")
    request.user = user
    store = DefaultConversationStore()
    messages = json.loads(called.all_messages_json())
    await store.save(Conversation(thread_id="floor", messages=messages), request=request)
    stored = await store.load("floor", request=request)
    assert stored is not None and stored.messages == messages, stored
    print(f"STORED and read back {len(stored.messages)} messages")


def main() -> None:
    _check_the_floors()
    with tempfile.TemporaryDirectory() as directory:
        database = {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(Path(directory) / "floor.sqlite3"),
        }
        settings.configure(
            SECRET_KEY="x",
            USE_TZ=True,
            INSTALLED_APPS=[
                "django.contrib.contenttypes",
                "django.contrib.auth",
                "django_spec_agents.contrib.store",
            ],
            DATABASES={"default": database},
        )
        django.setup()
        call_command("migrate", verbosity=0)
        asyncio.run(_run())


if __name__ == "__main__":
    main()
