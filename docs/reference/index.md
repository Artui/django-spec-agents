# Reference

Autodocumented from the package itself via `mkdocstrings` — every entry is
generated from the live source, nothing duplicated by hand.

- **[Agent](agent.md)** — `AgentConfig`, `build_agent`, `build_tool_catalog`,
  `build_toolset_catalog`,
  `AgentFactoryFn`.
- **[Registry](registry.md)** — `ToolRegistry`, `@tool`, `ToolSpec`,
  `ToolBinding`, `build_input_schema`, `ToolCategory` and the schema keys.
- **[Persistence](persistence.md)** — the store contracts, their value types,
  and the shipped implementations.
- **[Policy](policy.md)** — audit and the destructive-tool gate.
- **[Integrations](integrations.md)** — the `[specs]` and `[mcp]`
  bridges.

## Public surface

Everything below is importable from the top-level `django_spec_agents`
package. The two integration bridges are the exception: they live under
`django_spec_agents.integrations` and are imported lazily, so they are not
re-exported at the root.

```python
from django_spec_agents import (
    # agent
    AgentConfig,
    AgentFactoryFn,
    build_agent,
    build_tool_catalog,
    build_toolset_catalog,
    DetachedFileNotes,
    # registry
    ToolRegistry,
    ToolSpec,
    ToolBinding,
    tool,
    build_input_schema,
    ToolCategory,
    DESTRUCTIVE_METADATA_KEY,
    SELF_GATED_METADATA_KEY,
    X_CATEGORY_KEY,
    X_CONFIRM_KEY,
    X_DESTRUCTIVE_KEY,
    X_HIDDEN_KEY,
    X_SUMMARY_KEY,
    X_SUMMARY_TEMPLATE_KEY,
    # persistence
    ConversationStore,
    Conversation,
    ConversationMeta,
    NullConversationStore,
    DjangoSessionConversationStore,
    ModelConversationStore,
    ScopedConversationStore,
    ConditionalConversationStore,
    SearchableConversationStore,
    UnlinkableConversationStore,
    AttachmentStore,
    AttachmentRef,
    OpenedAttachment,
    NullAttachmentStore,
    ModelAttachmentStore,
    AnonymousOperationError,
    ApprovalClaiming,
    # policy
    AuditLogger,
    AuditEvent,
    CallClearance,
    AuditCapability,
    NullAuditLogger,
    LoggingAuditLogger,
    ToolGuard,
    ToolGuardConfig,
    ApprovalReviewerConfig,
    GrantedApprovals,
    ReviewedApprovals,
    AnsweredByMetadata,
    NEVER_AUTO_APPROVED,
    ANSWERED_BY_KEY,
    # child sessions
    ChildSessionsToolset,
    ChildLineage,
    ChildLineageRecord,
    ChildReport,
    child_lineage_for,
    report_frame,
    ChildSession,
    ChildSessionIndex,
    ChildSessionLimits,
    ChildSessionReceipt,
    ChildSessionRefusal,
    ChildSessionSpend,
    # who manages a skill or a widget
    Managed,
    ManagedLink,
    who_manages,
)
```
