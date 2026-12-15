from __future__ import annotations

import importlib
import types

import pytest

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
    ("django_spec_agents.persistence.types.conversation_meta", ["ConversationMeta"]),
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

PATHS = NOT_AT_THE_ROOT + LEAF_PATHS_OF_ROOT_NAMES + WIDGETS_PATHS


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
    from django_spec_agents.integrations import build_spec_capability

    assert isinstance(build_spec_capability, types.ModuleType)
