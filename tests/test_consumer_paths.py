from __future__ import annotations

import importlib
import types

import pytest

from django_spec_agents.integrations import build_spec_capability

# Imported by django-ag-ui and exported from no ``__all__`` of this package.
NOT_AT_THE_ROOT = [
    (
        "django_spec_agents.utils",
        ["AuthorizePredicate", "GetUser", "aauthorize", "auth_error_response", "authorize"],
    ),
    ("django_spec_agents.agent.attachment_toolset", ["build_attachment_toolset"]),
    ("django_spec_agents.agent.build_model", ["build_model"]),
    ("django_spec_agents.persistence.utils", ["owner_id_for", "resolve_owner_id"]),
    ("django_spec_agents.integrations.build_spec_capability", ["build_spec_capability"]),
    ("django_spec_agents.integrations.mcp", ["MCPToolset"]),
    ("django_spec_agents.integrations.resolve_spec_mapping", ["resolve_spec_mapping"]),
    ("django_spec_agents.integrations.types.spec_source", ["SpecSource"]),
    ("django_spec_agents.headless.run_headless", ["run_headless"]),
]

# Root names django-ag-ui imports from their leaf modules instead, in its package
# and its tests.
LEAF_PATHS_OF_ROOT_NAMES = [
    ("django_spec_agents.agent.agent_factory", ["build_agent"]),
    ("django_spec_agents.agent.build_tool_catalog", ["build_tool_catalog"]),
    ("django_spec_agents.agent.types.agent_config", ["AgentConfig"]),
    ("django_spec_agents.agent.types.agent_deps", ["AgentDeps"]),
    ("django_spec_agents.agent.types.agent_factory_fn", ["AgentFactoryFn"]),
    ("django_spec_agents.persistence.anonymous_operation_error", ["AnonymousOperationError"]),
    (
        "django_spec_agents.persistence.django_session_conversation_store",
        ["DjangoSessionConversationStore"],
    ),
    ("django_spec_agents.persistence.null_attachment_store", ["NullAttachmentStore"]),
    ("django_spec_agents.persistence.preflight_identifiers", ["preflight_identifiers"]),
    ("django_spec_agents.persistence.null_conversation_store", ["NullConversationStore"]),
    ("django_spec_agents.persistence.types.attachment_ref", ["AttachmentRef"]),
    ("django_spec_agents.persistence.types.attachment_store", ["AttachmentStore"]),
    ("django_spec_agents.persistence.types.conversation", ["Conversation"]),
    (
        "django_spec_agents.persistence.types.conversation_meta",
        ["ConversationMeta", "ConversationMetaList"],
    ),
    ("django_spec_agents.persistence.types.conversation_store", ["ConversationStore"]),
    ("django_spec_agents.persistence.types.opened_attachment", ["OpenedAttachment"]),
    ("django_spec_agents.policy.audit.logging_audit_logger", ["LoggingAuditLogger"]),
    ("django_spec_agents.policy.audit.null_audit_logger", ["NullAuditLogger"]),
    ("django_spec_agents.policy.audit.types.audit_event", ["AuditEvent"]),
    ("django_spec_agents.policy.audit.types.audit_logger", ["AuditLogger"]),
    ("django_spec_agents.policy.failure.types.tool_failure_config", ["ToolFailureConfig"]),
    ("django_spec_agents.policy.guard.types.tool_guard_config", ["ToolGuardConfig"]),
    ("django_spec_agents.registry.decorator", ["tool"]),
    ("django_spec_agents.registry.tool_registry", ["ToolRegistry"]),
    (
        "django_spec_agents.contrib.store.default_attachment_store",
        ["DefaultAttachmentStore"],
    ),
    (
        "django_spec_agents.contrib.store.default_conversation_store",
        ["DefaultConversationStore"],
    ),
    ("django_spec_agents.contrib.store.default_step_store", ["DefaultStepStore"]),
    (
        "django_spec_agents.contrib.store.models",
        [
            "StoredConversation",
            "StoredRun",
            "StoredSnapshot",
            "StoredStepEvent",
            "StoredToolEffect",
        ],
    ),
]

# Every widgets path django-ag-ui imports: the package has no names at its root.
WIDGETS_PATHS = [
    ("django_spec_agents.widgets.abstract_widget", ["AbstractWidget"]),
    ("django_spec_agents.widgets.abstract_widget_pin", ["AbstractWidgetPin"]),
    ("django_spec_agents.widgets.actions.bind_actions", ["bind_actions"]),
    ("django_spec_agents.widgets.actions.run_widget_action", ["run_widget_action"]),
    ("django_spec_agents.widgets.actions.surface_actions", ["surface_actions"]),
    ("django_spec_agents.widgets.actions.types.action_binding", ["ActionBinding"]),
    ("django_spec_agents.widgets.actions.types.action_status", ["ActionStatus"]),
    ("django_spec_agents.widgets.actions.types.bind_status", ["BindStatus"]),
    ("django_spec_agents.widgets.actions.utils", ["dump_binding", "unsent_keys"]),
    ("django_spec_agents.widgets.apply_path_outcomes", ["apply_path_outcomes"]),
    ("django_spec_agents.widgets.compiler", ["CompileStatus", "compile_recipe"]),
    ("django_spec_agents.widgets.compiler.compile_recipe", ["compile_recipe"]),
    ("django_spec_agents.widgets.invalid_widget_error", ["InvalidWidgetError"]),
    (
        "django_spec_agents.widgets.recipe",
        [
            "Recipe",
            "RecipeCall",
            "RecipeError",
            "RecipeEvaluator",
            "RecipePath",
            "resolve_arguments",
        ],
    ),
    ("django_spec_agents.widgets.recipe.same_value", ["same_value"]),
    ("django_spec_agents.widgets.recipe.types.default_call_limit", ["DEFAULT_CALL_LIMIT"]),
    ("django_spec_agents.widgets.recipe.types.max_call_limit", ["MAX_CALL_LIMIT"]),
    ("django_spec_agents.widgets.replay_tool_call", ["replay_tool_call"]),
    ("django_spec_agents.widgets.save_widget", ["save_widget"]),
    ("django_spec_agents.widgets.types.replay_call", ["ReplayCall"]),
    ("django_spec_agents.widgets.types.replay_mode", ["ReplayMode"]),
    ("django_spec_agents.widgets.types.replay_result", ["ReplayResult"]),
    ("django_spec_agents.widgets.types.replay_status", ["ReplayStatus"]),
    ("django_spec_agents.widgets.types.widget_draft", ["WidgetDraft"]),
    ("django_spec_agents.widgets.types.widget_mode", ["WidgetMode"]),
    ("django_spec_agents.widgets.types.widget_policy", ["WidgetPolicy"]),
    ("django_spec_agents.widgets.types.widget_scope", ["WidgetScope"]),
    ("django_spec_agents.widgets.widget_data", ["widget_data"]),
    ("django_spec_agents.widgets.widget_refresh_interval", ["widget_refresh_interval"]),
    ("django_spec_agents.widgets.widget_write_refused_error", ["WidgetWriteRefusedError"]),
]

# Names django-ag-ui imports from this package itself.
ROOT_PATHS = [
    (
        "django_spec_agents",
        [
            "AgentConfig",
            "AgentFactoryFn",
            "ApprovalReviewerConfig",
            "AttachmentInlineConfig",
            "AttachmentRef",
            "AttachmentStore",
            "AuditCapability",
            "AuditEvent",
            "AuditLogger",
            "Conversation",
            "ConversationMeta",
            "ConversationStore",
            "DESTRUCTIVE_METADATA_KEY",
            "DjangoSessionConversationStore",
            "GrantedApprovals",
            "IdentifierTooLongError",
            "LoggingAuditLogger",
            "LoopDetectionConfig",
            "Managed",
            "ModelAttachmentStore",
            "ModelConversationStore",
            "NullAttachmentStore",
            "NullAuditLogger",
            "NullConversationStore",
            "OpenedAttachment",
            "ResumableRunStore",
            "ReviewedApprovals",
            "RunNotParkedError",
            "ScopedConversationStore",
            "ToolBinding",
            "ToolCategory",
            "ToolFailureConfig",
            "ToolFailurePolicy",
            "ToolGuard",
            "ToolGuardConfig",
            "ToolRegistry",
            "ToolSpec",
            "X_CATEGORY_KEY",
            "X_CONFIRM_KEY",
            "X_DESTRUCTIVE_KEY",
            "X_SUMMARY_KEY",
            "build_agent",
            "build_input_schema",
            "build_run_waiting",
            "build_tool_catalog",
            "build_toolset_catalog",
            "preflight_identifiers",
            "tool",
            "who_manages",
        ],
    ),
]

# Names django-ag-ui imports from the root of a package that re-exports them.
PACKAGE_ROOT_PATHS = [
    (
        "django_spec_agents.connectors",
        [
            "AbstractConnector",
            "ApprovedTool",
            "AuthorizationFlow",
            "ConnectorLimits",
            "ConnectorNotConnectedError",
            "ConnectorPolicy",
            "ConnectorToolset",
            "ConnectorUrlRefusedError",
            "ConnectorViewRefusedError",
            "Credential",
            "CredentialStore",
            "TokenPair",
            "UrlPolicy",
            "connector_credential",
            "connector_http_client",
            "connector_server_toolset",
            "connector_toolsets",
            "connector_view_toolset",
            "credential_user",
            "delete_connector",
            "list_connector_tools",
            "snapshot_tool",
        ],
    ),
    (
        "django_spec_agents.guides",
        ["DEFAULT_GUIDE_BUDGET", "Guide", "Guides", "WithheldReason", "check_guides"],
    ),
    (
        "django_spec_agents.routines",
        [
            "AbstractRoutine",
            "InvalidRoutineError",
            "MAX_ROUTINES_PER_USER",
            "PreapprovedTool",
            "ROUTINE_AUTHORING_TOOLS",
            "ROUTINE_REFUSAL_CODES",
            "RoutineDraft",
            "RoutineFiringRefusedError",
            "RoutinePolicy",
            "RoutineSweep",
            "authorize_firing",
            "create_routine",
            "list_routines",
            "may_write_routine",
            "parse_schedule",
            "pause_routine",
            "pin_preapproved_tools",
            "update_routine",
        ],
    ),
    (
        "django_spec_agents.skills",
        [
            "AbstractSkill",
            "InvalidSkillError",
            "ReservedSkillNames",
            "SkillDraft",
            "SkillLimitError",
            "SkillPolicy",
            "SkillWriteRefusedError",
            "StoredSkills",
            "create_skill",
            "disable_skill",
            "enable_skill",
            "list_visible_skills",
            "update_skill",
        ],
    ),
    ("django_spec_agents.spec_tools", ["AgentConventions", "SpecCapability", "SpecToolset"]),
]

# Every other public path django-ag-ui imports; private names (a leading underscore) are left out.
LEAF_PATHS_OF_SUBPACKAGES = [
    ("django_spec_agents.child_sessions.child_lineage_for", ["child_lineage_for"]),
    ("django_spec_agents.child_sessions.child_sessions_toolset", ["ChildSessionsToolset"]),
    ("django_spec_agents.child_sessions.report_frame", ["report_frame"]),
    ("django_spec_agents.child_sessions.types.child_session", ["ChildSession"]),
    ("django_spec_agents.child_sessions.types.child_session_index", ["ChildSessionIndex"]),
    ("django_spec_agents.child_sessions.types.child_session_limits", ["ChildSessionLimits"]),
    ("django_spec_agents.child_sessions.types.child_session_spend", ["ChildSessionSpend"]),
    ("django_spec_agents.child_sessions.types.inbound_kind", ["InboundKind"]),
    ("django_spec_agents.child_sessions.types.inbound_queue", ["InboundQueue"]),
    ("django_spec_agents.child_sessions.types.message_origin", ["MessageOrigin"]),
    ("django_spec_agents.child_sessions.types.message_origin_key", ["MESSAGE_ORIGIN_KEY"]),
    ("django_spec_agents.child_sessions.types.message_task_key", ["MESSAGE_TASK_KEY"]),
    ("django_spec_agents.child_sessions.wake_thread", ["wake_thread"]),
    ("django_spec_agents.child_sessions.waking_inbound_queue", ["WakingInboundQueue"]),
    ("django_spec_agents.contrib.store.default_child_session_index", ["DefaultChildSessionIndex"]),
    ("django_spec_agents.contrib.store.default_inbound_queue", ["DefaultInboundQueue"]),
    ("django_spec_agents.contrib.store.default_run_store", ["DefaultRunStore"]),
    (
        "django_spec_agents.contrib.store.models",
        ["StoredRunEvent", "StoredRunLog", "StoredThreadRun"],
    ),
    ("django_spec_agents.headless.types.firing_queue", ["FiringQueue"]),
    ("django_spec_agents.headless.types.firing_state", ["FiringState"]),
    ("django_spec_agents.headless.types.headless_firing", ["HeadlessFiring"]),
    ("django_spec_agents.headless.types.headless_runner", ["HeadlessRunner"]),
    ("django_spec_agents.headless.types.headless_start", ["HeadlessStart"]),
    ("django_spec_agents.headless.types.outcome_firing_queue", ["OutcomeFiringQueue"]),
    ("django_spec_agents.headless.types.run_stop", ["RunStop"]),
    ("django_spec_agents.persistence.run_id_reused_error", ["RunIdReusedError"]),
    ("django_spec_agents.persistence.scoped_conversation_store", ["ScopedConversationStore"]),
    ("django_spec_agents.persistence.types.child_lineage_record", ["ChildLineageRecord"]),
    ("django_spec_agents.persistence.types.run_claim", ["RunClaim"]),
    ("django_spec_agents.persistence.types.run_log_entry", ["RunLogEntry"]),
    ("django_spec_agents.persistence.types.run_outcome", ["RunOutcome"]),
    ("django_spec_agents.persistence.types.run_store", ["RunStore"]),
    ("django_spec_agents.persistence.types.run_waiting", ["RunWaiting"]),
    (
        "django_spec_agents.persistence.types.searchable_conversation_store",
        ["SearchableConversationStore"],
    ),
    ("django_spec_agents.persistence.types.thread_ref", ["ThreadRef"]),
    ("django_spec_agents.persistence.types.thread_run_state", ["ThreadRunState"]),
    ("django_spec_agents.persistence.types.thread_run_status", ["ThreadRunStatus"]),
    (
        "django_spec_agents.persistence.types.unlinkable_conversation_store",
        ["UnlinkableConversationStore"],
    ),
    ("django_spec_agents.persistence.types.waiting_connector", ["WaitingConnector"]),
    ("django_spec_agents.persistence.types.watchable_run_store", ["WatchableRunStore"]),
    ("django_spec_agents.skills.types.create_skill_name", ["CREATE_SKILL_NAME"]),
    ("django_spec_agents.spec_tools.spec_toolset", ["UndescribedToolWarning"]),
    ("django_spec_agents.types.connector_metadata_key", ["CONNECTOR_METADATA_KEY"]),
]

# Modules and names django-ag-ui reaches by string: import_module and monkeypatch targets.
PATCH_TARGETS = [
    ("django_spec_agents.connectors.connector_toolsets", ["server_toolset_and_client"]),
    ("django_spec_agents.connectors.utils", ["connector_http_client"]),
    ("django_spec_agents.skills.utils", ["MAX_VISIBLE_SKILLS"]),
]

# Old module paths whose names now live in a file of their own.
MOVED_NAMES = [
    ("django_spec_agents.checks", ["check_configured_models"]),
    ("django_spec_agents.contrib.agent_users.models", ["AgentUser"]),
    (
        "django_spec_agents.contrib.store.models",
        [
            "ConversationAttachment",
            "StoredAttachment",
            "StoredConversation",
            "StoredInboundMessage",
            "StoredInboxClaim",
            "StoredMemory",
            "StoredMemoryOperation",
            "StoredMessage",
            "StoredRun",
            "StoredRunEvent",
            "StoredRunLog",
            "StoredSnapshot",
            "StoredSpendCounter",
            "StoredSpendMarker",
            "StoredStepEvent",
            "StoredThreadRun",
            "StoredToolEffect",
            "WidgetAttachment",
        ],
    ),
    ("django_spec_agents.registry.decorator", ["F"]),
    ("django_spec_agents.spec_tools.spec_toolset", ["UnguardedSpecWarning"]),
    ("django_spec_agents.widgets.actions.types.actions_draft", ["ActionsDraft", "DraftedAction"]),
]

PATHS = (
    NOT_AT_THE_ROOT
    + LEAF_PATHS_OF_ROOT_NAMES
    + WIDGETS_PATHS
    + ROOT_PATHS
    + PACKAGE_ROOT_PATHS
    + LEAF_PATHS_OF_SUBPACKAGES
    + PATCH_TARGETS
    + MOVED_NAMES
)


@pytest.mark.parametrize(
    ("module", "names"),
    PATHS,
    ids=[module for module, _ in PATHS],
)
def test_the_path_holds_the_names(module: str, names: list[str]) -> None:
    imported = importlib.import_module(module)
    # A submodule of the same name would stand in for a dropped re-export.
    held = {
        name for name, value in vars(imported).items() if not isinstance(value, types.ModuleType)
    }
    assert [name for name in names if name not in held] == []


def test_the_integrations_package_hands_out_the_builder_module() -> None:
    # The package must re-export nothing, or a function would shadow the submodule.
    assert isinstance(build_spec_capability, types.ModuleType)
