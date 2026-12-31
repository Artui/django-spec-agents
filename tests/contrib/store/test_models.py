from __future__ import annotations

import pytest

from django_spec_agents.contrib.store.models import (
    ConversationAttachment,
    StoredApprovalClaim,
    StoredAttachment,
    StoredConversation,
    StoredInboundMessage,
    StoredInboxClaim,
    StoredMemory,
    StoredMemoryOperation,
    StoredMessage,
    StoredRun,
    StoredRunEvent,
    StoredRunLog,
    StoredSnapshot,
    StoredSnapshotKey,
    StoredStepEvent,
    StoredThreadRun,
    StoredToolEffect,
    WidgetAttachment,
)


@pytest.mark.parametrize(
    ("instance", "expected"),
    [
        (StoredConversation(thread_id="t1", title="Trip planning"), "Trip planning"),
        (StoredConversation(thread_id="t1", title=""), "t1"),
        (StoredMessage(conversation=StoredConversation(thread_id="t1"), position=2), "t1#2"),
        (StoredAttachment(attachment_id="a1", name="notes.txt"), "notes.txt"),
        (StoredAttachment(attachment_id="a1", name=""), "a1"),
        (
            ConversationAttachment(
                conversation=StoredConversation(thread_id="t1"),
                attachment=StoredAttachment(attachment_id="a1"),
            ),
            "t1:a1",
        ),
        (StoredRun(run_id="run-1"), "run-1"),
        (StoredStepEvent(run_id="run-1", kind="run_started"), "run-1:run_started"),
        (StoredSnapshot(run_id="run-1", step_index=3), "run-1@3"),
        (
            StoredSnapshotKey(run_id="run-1", idempotency_digest="0123456789abcdef"),
            "run-1:0123456789ab",
        ),
        (StoredToolEffect(run_id="run-1", tool_call_id="c1", status="started"), "run-1:c1:started"),
        (StoredMemory(path="u-7/main/MEMORY.md"), "u-7/main/MEMORY.md"),
        (StoredMemoryOperation(operation_id="op-1"), "op-1"),
        (StoredThreadRun(thread_id="t1", status="waiting"), "t1:waiting"),
        (StoredRunLog(run_id="r1"), "r1"),
        (StoredRunEvent(log=StoredRunLog(run_id="r1"), seq=3), "r1#3"),
        (StoredInboundMessage(id=4, scope="a", thread_id="t1"), "a:t1#4"),
        (StoredInboundMessage(id=5, thread_id="t1"), ":t1#5"),
        (
            StoredApprovalClaim(run_id="r1", tool_call_digest="0123456789abcdef", claimed_by="r2"),
            "r1:0123456789ab@r2",
        ),
        (StoredInboxClaim(scope="a", thread_id="t1", run_id="r1"), "a:t1@r1"),
        (StoredInboxClaim(thread_id="t1", run_id="r1"), ":t1@r1"),
        (
            WidgetAttachment(
                widget_key="app.widget:4", attachment=StoredAttachment(attachment_id="a1")
            ),
            "app.widget:4:a1",
        ),
    ],
    ids=[
        "conversation-title",
        "conversation-thread-id-fallback",
        "message-thread-and-position",
        "attachment-name",
        "attachment-id-fallback",
        "conversation-attachment-link",
        "run-id",
        "step-event-run-and-kind",
        "snapshot-run-and-step",
        "snapshot-key-run-and-digest",
        "tool-effect-run-call-status",
        "memory-path",
        "memory-operation-id",
        "thread-run-status",
        "run-log-id",
        "run-event-run-and-seq",
        "inbound-message-scope-thread-and-id",
        "inbound-message-absent-scope",
        "approval-claim-run-call-and-holder",
        "inbox-claim-scope-thread-and-run",
        "inbox-claim-absent-scope",
        "widget-attachment-link",
    ],
)
def test_str_names_the_row(instance: object, expected: str) -> None:
    assert str(instance) == expected
