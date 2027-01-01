from __future__ import annotations

import json
import pathlib
import re
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.apps import apps
from django.db import connection
from django.db.models.signals import pre_delete
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai_harness.step_persistence import (
    ContinuableSnapshot,
    RunRecord,
    StepEvent,
    ToolEffectRecord,
    continue_run,
)

from django_spec_agents import InboundKind, ScopedConversationStore
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import (
    StoredApprovalClaim,
    StoredInboundMessage,
    StoredRun,
    StoredRunLog,
    StoredSnapshot,
    StoredStepEvent,
    StoredThreadRun,
    StoredToolEffect,
)
from django_spec_agents.persistence.run_not_parked_error import RunNotParkedError
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.contrib.store.reads_elsewhere import ReadsElsewhere
from tests.request_helpers import authed_request

pytestmark = pytest.mark.django_db(transaction=True)

_LEASE = timedelta(minutes=5)
_PAGE = (pathlib.Path(__file__).resolve().parents[3] / "docs" / "storage.md").read_text()


def _plain() -> ConversationStore:
    return DefaultConversationStore()


def _column(scope: str) -> ConversationStore:
    return DefaultConversationStore(scope=scope)


def _prefixed(scope: str) -> ConversationStore:
    return ScopedConversationStore(DefaultConversationStore(), scope=scope)


def _wrapped_in_a_scope() -> ConversationStore:
    """Files ``t1`` as the key ``b:t1`` in the scope ``s``."""
    return ScopedConversationStore(DefaultConversationStore(scope="s"), scope="b")


async def _save(
    store: ConversationStore, text: str, thread_id: str = "t1", *, pk: str = "7"
) -> None:
    message = {"role": "user", "content": text}
    await store.save(
        Conversation(thread_id=thread_id, messages=[message]), request=authed_request(pk)
    )


async def _step(text: str, thread_id: str = "t1", *, pk: str = "7", run_id: str = "r1") -> None:
    """What a run's step recorder writes: an event, a tool effect and a snapshot."""
    await _call(text, thread_id, pk=pk, run_id=run_id)
    await DefaultStepStore(authed_request(pk)).save_snapshot(
        ContinuableSnapshot(
            run_id=run_id,
            step_index=1,
            messages=[ModelRequest(parts=[UserPromptPart(content=text)])],
            conversation_id=thread_id,
            timestamp=timezone.now(),
        )
    )


async def _call(text: str, thread_id: str, *, pk: str = "7", run_id: str) -> None:
    """A tool call's event and effect, with no run row and no snapshot."""
    steps, now = DefaultStepStore(authed_request(pk)), timezone.now()
    await steps.append_event(
        StepEvent(
            run_id=run_id,
            kind="tool_call_failed",
            step_index=1,
            timestamp=now,
            conversation_id=thread_id,
            error=text,
        )
    )
    await steps.record_tool_effect(
        ToolEffectRecord(
            tool_call_id="c1",
            tool_name="look_up",
            run_id=run_id,
            status="completed",
            started_at=now,
            effect_summary=text,
        )
    )


async def _begin(
    text: str, thread_id: str = "t1", *, pk: str = "7", run_id: str = "r1", scope: str = ""
) -> None:
    """A run that has claimed its thread, logged its text and saved a step."""
    runs, request = DefaultRunStore(), authed_request(pk)
    await runs.claim(thread_id, run_id, request=request, lease=_LEASE)
    await runs.append(run_id, [{"type": "TEXT", "delta": text}], request=request)
    key = f"{scope}{run_id}"
    await DefaultStepStore(request).register_run(
        RunRecord(run_id=key, conversation_id=thread_id, metadata={"asked": text})
    )
    await _step(text, thread_id, pk=pk, run_id=key)


async def _run(
    text: str, thread_id: str = "t1", *, pk: str = "7", run_id: str = "r1", scope: str = ""
) -> None:
    """A run that ended waiting on an approval that quotes the thread."""
    await _begin(text, thread_id, pk=pk, run_id=run_id, scope=scope)
    waiting = (RunWaiting(kind="approval", summary=text, tool_call_id="c1", destructive=True),)
    await DefaultRunStore().finish(
        thread_id, run_id, RunOutcome.WAITING, request=authed_request(pk), waiting=waiting
    )


async def _without_steps(
    thread_id: str, run_id: str, outcome: RunOutcome = RunOutcome.WAITING
) -> None:
    """A run on a mount that records no steps: its log and its thread's status only."""
    runs, request = DefaultRunStore(), authed_request()
    await runs.claim(thread_id, run_id, request=request, lease=_LEASE)
    await runs.append(run_id, [{"type": "TEXT", "delta": thread_id}], request=request)
    held = (RunWaiting(kind="approval", summary="ok?", tool_call_id="c1", destructive=True),)
    waiting = held if outcome is RunOutcome.WAITING else ()
    await runs.finish(thread_id, run_id, outcome, request=request, waiting=waiting)


async def _tell(text: str, thread_id: str = "t1", *, pk: str = "7", scope: str = "a") -> None:
    await DefaultInboundQueue().enqueue(
        ThreadRef(thread_id, scope), InboundKind.REPORT, {"text": text}, request=authed_request(pk)
    )


async def _holding(text: str) -> set[str]:
    """Every model of the app, those of a later release too, with a row that holds ``text``."""
    return {
        model.__name__
        for model in apps.get_app_config("django_spec_agents_store").get_models()
        if text in json.dumps([row async for row in model.objects.values_list()], default=str)
    }


_EVERY_TABLE = {
    "StoredConversation",
    "StoredInboundMessage",
    "StoredMessage",
    "StoredRun",
    "StoredRunEvent",
    "StoredSnapshot",
    "StoredStepEvent",
    "StoredThreadRun",
    "StoredToolEffect",
}
_RUN_TABLES = _EVERY_TABLE - {"StoredConversation", "StoredMessage"}


@pytest.mark.parametrize("store", [_plain(), _column("a"), _prefixed("a")])
@pytest.mark.parametrize("step_scope", ["", "steps:"])
async def test_no_table_holds_the_text_of_a_deleted_thread(
    store: ConversationStore, step_scope: str
) -> None:
    await _save(store, "secret")
    await _run("secret", scope=step_scope)
    await _tell("secret")
    assert await _holding("secret") == _EVERY_TABLE

    await store.delete("t1", request=authed_request())

    assert await _holding("secret") == set()
    assert not await StoredRunLog.objects.aexists()


async def test_another_owners_thread_with_the_same_id_keeps_its_rows() -> None:
    for pk, text in (("7", "mine"), ("8", "theirs")):
        await _save(_plain(), text, pk=pk)
        await _run(text, pk=pk)
        await _tell(text, pk=pk)

    await _plain().delete("t1", request=authed_request("7"))

    assert await _holding("mine") == set()
    assert await _holding("theirs") == _EVERY_TABLE


async def test_another_thread_of_the_owner_keeps_its_rows() -> None:
    for thread_id, run_id, text in (("t1", "r1", "gone"), ("t2", "r2", "kept")):
        await _save(_plain(), text, thread_id)
        await _run(text, thread_id, run_id=run_id)
        await _tell(text, thread_id)

    await _plain().delete("t1", request=authed_request())

    assert await _holding("gone") == set()
    assert await _holding("kept") == _EVERY_TABLE


@pytest.mark.parametrize(
    ("first", "last"),
    [
        (_column("a"), _column("b")),
        (_prefixed("a"), _prefixed("b")),
        (_column("a"), _prefixed("b")),
        (_prefixed("a"), _column("b")),
        (_plain(), _column("b")),
        (_prefixed("a"), _plain()),
    ],
)
async def test_the_rows_stay_until_the_last_thread_with_the_id_is_deleted(
    first: ConversationStore, last: ConversationStore
) -> None:
    await _save(first, "first")
    await _save(last, "last")
    await _run("shared")
    await _tell("shared")

    await first.delete("t1", request=authed_request())

    assert await _holding("shared") == _RUN_TABLES

    await last.delete("t1", request=authed_request())

    assert await _holding("shared") == set()


async def test_a_thread_whose_id_only_ends_the_same_keeps_no_rows_back() -> None:
    await _save(_plain(), "other", "not-t1")
    await _save(_plain(), "secret")
    await _run("secret")

    await _plain().delete("t1", request=authed_request())

    assert await _holding("secret") == set()


@pytest.mark.parametrize(
    ("store", "thread_id"), [(_column("a"), "x:t1"), (_wrapped_in_a_scope(), "t1")]
)
async def test_a_key_with_a_prefix_in_a_scope_keeps_the_rows_back(
    store: ConversationStore, thread_id: str
) -> None:
    await _save(store, "other", thread_id)
    await _save(_plain(), "secret")
    await _run("secret")

    await _plain().delete("t1", request=authed_request())

    assert await _holding("secret") == _RUN_TABLES - {"StoredInboundMessage"}


async def test_a_wrapped_thread_in_a_scope_leaves_its_runs_rows_to_the_clean_up() -> None:
    await _save(_wrapped_in_a_scope(), "secret")
    await _run("secret")

    await _wrapped_in_a_scope().delete("t1", request=authed_request())

    assert await _holding("secret") == _RUN_TABLES - {"StoredInboundMessage"}

    await StoredRun.objects.aupdate(started_at=timezone.now() - timedelta(days=8))
    await sync_to_async(_clean_up)()

    assert await _holding("secret") == set()


async def test_a_thread_whose_own_id_has_a_colon_loses_its_rows() -> None:
    await _save(_plain(), "secret", "x:t1")
    await _run("secret", "x:t1")

    await _plain().delete("x:t1", request=authed_request())

    assert await _holding("secret") == set()


async def test_in_a_scope_an_id_with_a_colon_names_its_own_thread_alone() -> None:
    await _save(_column("a"), "gone", "x:t1")
    await _run("gone", "x:t1")
    await _run("kept", "t1", run_id="r2")

    await _column("a").delete("x:t1", request=authed_request())

    assert await _holding("gone") == set()
    assert await _holding("kept") == _RUN_TABLES - {"StoredInboundMessage"}


async def test_another_scopes_thread_whose_id_has_the_colon_keeps_its_rows() -> None:
    await _save(_plain(), "gone", "x:t1")
    await _save(_column("b"), "kept", "x:t1")
    await _run("kept", "x:t1")

    await _plain().delete("x:t1", request=authed_request())

    assert await _holding("kept") == _EVERY_TABLE - {"StoredInboundMessage"}


async def test_a_thread_that_is_not_saved_keeps_only_a_live_runs_rows() -> None:
    await _save(_plain(), "saved", "order:42")
    await _run("unsaved", "42")
    await _begin("live", "42", run_id="r2")
    await _tell("queued", "42")

    await _plain().delete("order:42", request=authed_request())

    assert await _holding("unsaved") == await _holding("queued") == set()
    assert await _holding("live") == _RUN_TABLES - {"StoredInboundMessage", "StoredThreadRun"}


async def test_a_delete_that_matches_no_thread_deletes_no_rows() -> None:
    await _run("kept")

    await _plain().delete("t1", request=authed_request())

    assert await _holding("kept") == _RUN_TABLES - {"StoredInboundMessage"}


class _Refusing(DefaultConversationStore):
    def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
        raise ValueError("refused")


async def test_a_hook_that_raises_keeps_the_rows() -> None:
    await _save(_plain(), "kept")
    await _run("kept")
    await _tell("kept")

    with pytest.raises(ValueError, match="refused"):
        await _Refusing().delete("t1", request=authed_request())

    assert await _holding("kept") == _EVERY_TABLE


async def test_the_step_rows_are_read_where_they_are_deleted() -> None:
    await _save(_plain(), "secret")
    await _run("secret")

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]):
        await _plain().delete("t1", request=authed_request())

    assert await _holding("secret") == set()


async def test_the_effects_of_a_run_another_thread_has_since_registered_stay() -> None:
    await _save(_plain(), "gone")
    await _step("gone")
    record = RunRecord(run_id="r1", conversation_id="t2")
    await DefaultStepStore(authed_request()).register_run(record)

    await _plain().delete("t1", request=authed_request())

    assert await _holding("gone") == {"StoredToolEffect"}
    assert await StoredRun.objects.filter(conversation_id="t2").acount() == 1


async def test_a_run_id_that_another_owner_has_too_keeps_no_effect_back() -> None:
    await _save(_plain(), "secret")
    await _run("secret")
    await _run("theirs", "t2", pk="8")

    await _plain().delete("t1", request=authed_request("7"))

    assert await _holding("secret") == set()


@pytest.mark.parametrize("step_scope", ["", "steps:"])
async def test_a_live_run_goes_on_and_keeps_its_own_rows(step_scope: str) -> None:
    runs, request = DefaultRunStore(), authed_request()
    await _save(_plain(), "before")
    await _run("before", scope=step_scope)
    await _begin("live", run_id="r2", scope=step_scope)

    await _plain().delete("t1", request=request)

    assert await _holding("before") == set()
    assert await _holding("live") == {
        "StoredRun",
        "StoredRunEvent",
        "StoredSnapshot",
        "StoredStepEvent",
        "StoredToolEffect",
    }
    assert await runs.append("r2", [{"type": "TEXT", "delta": "more"}], request=request) == 2
    await _step("after", run_id=f"{step_scope}r2")
    assert await runs.finish("t1", "r2", RunOutcome.COMPLETED, request=request)
    steps = DefaultStepStore(request)
    assert await continue_run(steps, run_id=f"{step_scope}r2")
    with pytest.raises(LookupError):
        await continue_run(steps, run_id=f"{step_scope}r1", include_interrupted=True)

    # What a transport does that saves the thread as its run ends, and the person deletes it again.
    await _save(_plain(), "after")
    await _plain().delete("t1", request=request)

    assert await _holding("live") == await _holding("after") == set()


async def test_a_live_run_whose_id_ends_another_runs_keeps_only_its_own_rows() -> None:
    await _save(_plain(), "before")
    await _run("before", run_id="not-r2")
    await _begin("live", run_id="r2")

    await _plain().delete("t1", request=authed_request())

    assert await _holding("before") == set()


async def test_a_run_whose_lease_ran_out_loses_its_rows() -> None:
    await _save(_plain(), "secret")
    await _begin("secret")
    await StoredThreadRun.objects.aupdate(lease_expires_at=timezone.now() - timedelta(seconds=1))

    await _plain().delete("t1", request=authed_request())

    assert await _holding("secret") == set()


async def test_without_a_run_store_a_live_runs_later_rows_go_with_the_next_delete() -> None:
    steps = DefaultStepStore(authed_request())
    await _save(_plain(), "before")
    await steps.register_run(RunRecord(run_id="r1", conversation_id="t1"))
    await _step("before")

    await _plain().delete("t1", request=authed_request())
    await _step("after")

    assert await _holding("before") == set()
    assert await _holding("after") == {"StoredSnapshot", "StoredStepEvent", "StoredToolEffect"}
    assert await continue_run(steps, run_id="r1")

    await _save(_plain(), "after")
    await _plain().delete("t1", request=authed_request())

    assert await _holding("after") == set()


async def test_a_run_of_a_deleted_thread_can_no_longer_be_resumed() -> None:
    steps = DefaultStepStore(authed_request())
    await _save(_plain(), "secret")
    await _run("secret")
    assert await continue_run(steps, run_id="r1")

    await _plain().delete("t1", request=authed_request())

    with pytest.raises(LookupError):
        await continue_run(steps, run_id="r1", include_interrupted=True)


async def test_a_killed_first_run_of_a_fork_can_be_resumed_after_its_source_is_deleted() -> None:
    steps = DefaultStepStore(authed_request())
    await _save(_plain(), "source")
    await _run("source")
    record = RunRecord(run_id="r2", conversation_id="t2", parent_run_id="r1")
    await steps.register_run(record)
    await _step("forked", "t2", run_id="r2")

    await _plain().delete("t1", request=authed_request())

    assert await _holding("source") == set()
    [message] = await continue_run(steps, run_id="r2")
    assert message.parts[0].content == "forked"
    assert replace(await steps.get_run(run_id="r2"), started_at=record.started_at) == record


async def test_a_childs_rows_stay_when_its_parent_is_deleted() -> None:
    asked = [{"role": "user", "content": "child"}]
    child = Conversation(thread_id="c1", messages=asked, parent=ThreadRef("t1"))
    await _save(_plain(), "parent")
    await _plain().save(child, request=authed_request())
    await _run("parent")
    await _run("child", "c1", run_id="r2")
    await _tell("child", "c1")

    await _plain().delete("t1", request=authed_request())

    assert await _holding("parent") == set()
    assert await _holding("child") == _EVERY_TABLE


async def _keyed(run_id: str, thread_id: str, *, pk: str = "7", key: str = "0") -> None:
    """The run row, the event and two snapshots of a run, each sent with its key."""
    steps = DefaultStepStore(authed_request(pk))
    record = RunRecord(run_id=run_id, conversation_id=thread_id, registration_id=key)
    await steps.register_run(record)
    named = {"run_id": run_id, "conversation_id": thread_id, "step_index": 1}
    await steps.append_event(StepEvent(kind="run_started", idempotency_key=key, **named))
    for save in (key, f"{key}+"):
        await steps.save_snapshot(ContinuableSnapshot(messages=[], idempotency_key=save, **named))


_KEYED = {"StoredRun", "StoredSnapshot", "StoredSnapshotKey", "StoredStepEvent"}


async def test_the_keys_of_a_run_go_with_its_thread_and_no_others() -> None:
    await _save(_plain(), "asked")
    await _keyed("run-gone", "t1")
    await _keyed("run-kept", "t2")
    await _keyed("run-gone", "t1", pk="8")
    assert await _holding("run-gone") == await _holding("run-kept") == _KEYED

    await _plain().delete("t1", request=authed_request("7"))

    assert await _holding("run-kept") == _KEYED
    await _save(_plain(), "asked", pk="8")
    await _plain().delete("t1", request=authed_request("8"))
    assert await _holding("run-gone") == set()

    await _keyed("run-gone", "t1")
    assert await _holding("run-gone") == _KEYED


async def test_a_live_run_keeps_its_keys() -> None:
    await _save(_plain(), "asked")
    lease = {"request": authed_request(), "lease": _LEASE}
    await DefaultRunStore().claim("t1", "run-live", **lease)
    await _keyed("run-live", "t1")

    await _plain().delete("t1", request=authed_request())

    assert await _holding("run-live") == _KEYED | {"StoredRunLog", "StoredThreadRun"}


async def test_the_keys_of_a_run_another_thread_has_since_registered_stay() -> None:
    await _save(_plain(), "asked")
    await _keyed("run-moved", "t1")
    record = RunRecord(run_id="run-moved", conversation_id="t2")
    await DefaultStepStore(authed_request()).register_run(record)

    await _plain().delete("t1", request=authed_request())

    assert await _holding("run-moved") == {"StoredRun", "StoredSnapshotKey"}


async def test_an_approval_claim_outlives_its_thread() -> None:
    steps = DefaultStepStore(authed_request())
    await _save(_plain(), "secret")
    await _run("secret")
    claim = {"run_id": "r1", "tool_call_id": "c1", "lease": _LEASE}
    assert await steps.claim_approval(claimed_by="r2", **claim)
    before = await StoredApprovalClaim.objects.values().aget()

    await _plain().delete("t1", request=authed_request())

    assert await StoredApprovalClaim.objects.values().aget() == before
    assert not await steps.claim_approval(claimed_by="r3", **claim)


def _clean_up() -> None:
    """Run the block that the page tells a project to run."""
    [block] = re.findall(r"^```python\n([^`]*delete_thread_records[^`]*)^```", _PAGE, re.MULTILINE)
    exec(compile(block, "storage.md", "exec"), {})


async def test_the_documented_clean_up_removes_what_an_older_release_left() -> None:
    await _save(_plain(), "kept", "t2")
    await _run("kept", "t2", run_id="r2")
    await _run("left", scope="steps:")
    await _step("later", "t3", run_id="r3")
    await _tell("left", "t4")
    await _run("recent", "t5", run_id="r5")
    await _call("events", "t6", run_id="r6")
    await _without_steps("parked", "r7")
    await _without_steps("logged", "r8", RunOutcome.COMPLETED)
    await _without_steps("unlogged", "r9")
    await _without_steps("new", "r10")
    await _without_steps("idle", "r11", RunOutcome.COMPLETED)
    await StoredRunLog.objects.filter(thread_id__in=["unlogged", "idle"]).adelete()
    past = timezone.now() - timedelta(days=8)
    recent = ["t5", "new"]
    await StoredRunLog.objects.exclude(thread_id__in=recent).aupdate(updated_at=past)
    await StoredThreadRun.objects.exclude(thread_id__in=recent).aupdate(updated_at=past)
    await StoredRun.objects.exclude(conversation_id="t5").aupdate(started_at=past)
    await StoredSnapshot.objects.exclude(conversation_id="t5").aupdate(timestamp=past)
    await StoredStepEvent.objects.exclude(conversation_id="t5").aupdate(timestamp=past)
    await StoredInboundMessage.objects.aupdate(created_at=past)
    await _tell("today", "idle")

    await sync_to_async(_clean_up)()

    assert await _holding("left") == await _holding("later") == set()
    assert await _holding("events") == set()
    assert await _holding("kept") == _EVERY_TABLE - {"StoredInboundMessage"}
    assert await _holding("recent") == _RUN_TABLES - {"StoredInboundMessage"}
    # Idle thread rows stay for good, so the loop must not walk them: this one's message stays.
    assert await _holding("today") == {"StoredInboundMessage"}
    logged = {thread async for thread in StoredRunLog.objects.values_list("thread_id", flat=True)}
    assert logged == {"t2", "t5", "new"}
    parked = StoredThreadRun.objects.filter(status="waiting")
    waiting = {thread async for thread in parked.values_list("thread_id", flat=True)}
    assert waiting == {"t2", "t5", "new"}


async def _settled(*, steps: bool) -> None:
    """``t1``, whose run ``r1`` parked on a page tool that has since been given its result."""
    runs, request = DefaultRunStore(), authed_request()
    if steps:
        await _begin("secret")
    else:
        await runs.claim("t1", "r1", request=request, lease=_LEASE)
    page = RunWaiting(kind="external", summary="read", tool_call_id="p1", destructive=False)
    await runs.finish("t1", "r1", RunOutcome.WAITING, request=request, waiting=(page,))
    assert await runs.settle_waiting("t1", "r1", ("p1",), request=request)
    past = timezone.now() - timedelta(days=8)
    for model, column in (
        (StoredRun, "started_at"),
        (StoredSnapshot, "timestamp"),
        (StoredStepEvent, "timestamp"),
        (StoredRunLog, "updated_at"),
        (StoredThreadRun, "updated_at"),
    ):
        await model.objects.aupdate(**{column: past})


@pytest.mark.parametrize("steps", [False, True])
async def test_the_documented_clean_up_ends_a_settled_wait_of_a_deleted_thread(
    steps: bool,
) -> None:
    await _settled(steps=steps)

    await sync_to_async(_clean_up)()

    assert not await StoredRunLog.objects.aexists()
    with pytest.raises(RunNotParkedError):
        await DefaultRunStore().claim(
            "t1", "r2", request=authed_request(), lease=_LEASE, resumes="r1"
        )


async def test_the_documented_clean_up_keeps_a_settled_wait_of_a_saved_thread() -> None:
    await _save(_plain(), "secret")
    await _settled(steps=True)

    await sync_to_async(_clean_up)()

    claim = await DefaultRunStore().claim(
        "t1", "r2", request=authed_request(), lease=_LEASE, resumes="r1"
    )
    assert claim.claimed
    assert await DefaultStepStore(authed_request()).latest_snapshot(run_id="r1") is not None
    assert await StoredRunLog.objects.filter(run_id="r1").aexists()


def test_a_delete_reads_no_messages_of_a_snapshot() -> None:
    async_to_sync(_save)(_plain(), "secret")
    async_to_sync(_run)("secret")

    def listener(**kwargs: Any) -> None: ...

    pre_delete.connect(listener, sender=StoredSnapshot)
    try:
        with CaptureQueriesContext(connection) as ran:
            async_to_sync(_plain().delete)("t1", request=authed_request())
    finally:
        pre_delete.disconnect(listener, sender=StoredSnapshot)

    read = [q["sql"] for q in ran if q["sql"].startswith("SELECT") and "snapshot" in q["sql"]]
    assert read
    assert not any('"messages"' in sql for sql in read)


async def test_more_runs_than_one_batch_are_deleted() -> None:
    now = timezone.now()
    await _save(_plain(), "secret")
    names = [f"r{number}" for number in range(501)]
    for model, fields in (
        (StoredRun, {"conversation_id": "t1", "started_at": now}),
        (StoredSnapshot, {"conversation_id": "t1", "step_index": 0, "timestamp": now}),
        (StoredStepEvent, {"conversation_id": "t1", "step_index": 0, "timestamp": now}),
        (StoredToolEffect, {"tool_call_id": "c1", "started_at": now}),
    ):
        rows = [model(owner_id="7", run_id=name, **fields) for name in names]
        await model.objects.abulk_create(rows)

    await _plain().delete("t1", request=authed_request())

    for model in (StoredRun, StoredSnapshot, StoredStepEvent, StoredToolEffect):
        assert not await model.objects.aexists()
