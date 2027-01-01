# Widgets

Storing a widget, compiling and evaluating its recipe, replaying its calls, and running its
buttons. See
[Saved widgets](../widgets.md) for the narrative. Each name imports from the module its
heading gives.

## `widgets.abstract_widget.AbstractWidget`

::: django_spec_agents.widgets.abstract_widget.AbstractWidget

## `widgets.abstract_widget_pin.AbstractWidgetPin`

::: django_spec_agents.widgets.abstract_widget_pin.AbstractWidgetPin

## `widgets.types.widget_policy.WidgetPolicy`

::: django_spec_agents.widgets.types.widget_policy.WidgetPolicy

`Managed`, which its `managed` hook answers, and `who_manages`, which asks the hook, are on the
[Skills](skills.md#managed) page, since both kinds of policy share them.

## `widgets.save_widget.save_widget`

::: django_spec_agents.widgets.save_widget.save_widget

## `widgets.change_widget_scope.change_widget_scope`

::: django_spec_agents.widgets.change_widget_scope.change_widget_scope

## `widgets.types.widget_draft.WidgetDraft`

::: django_spec_agents.widgets.types.widget_draft.WidgetDraft

## `widgets.types.widget_mode.WidgetMode`

::: django_spec_agents.widgets.types.widget_mode.WidgetMode

## `widgets.types.widget_scope.WidgetScope`

::: django_spec_agents.widgets.types.widget_scope.WidgetScope

## `widgets.invalid_widget_error.InvalidWidgetError`

::: django_spec_agents.widgets.invalid_widget_error.InvalidWidgetError

## `widgets.widget_write_refused_error.WidgetWriteRefusedError`

::: django_spec_agents.widgets.widget_write_refused_error.WidgetWriteRefusedError

## `widgets.widget_refresh_interval.widget_refresh_interval`

::: django_spec_agents.widgets.widget_refresh_interval.widget_refresh_interval

## `widgets.uncovered_pointers.uncovered_pointers`

::: django_spec_agents.widgets.uncovered_pointers.uncovered_pointers

## `widgets.widget_data.widget_data`

::: django_spec_agents.widgets.widget_data.widget_data

## `widgets.replay_tool_call.replay_tool_call`

::: django_spec_agents.widgets.replay_tool_call.replay_tool_call

## `widgets.types.replay_call.ReplayCall`

::: django_spec_agents.widgets.types.replay_call.ReplayCall

## `widgets.types.replay_mode.ReplayMode`

::: django_spec_agents.widgets.types.replay_mode.ReplayMode

## `widgets.types.replay_result.ReplayResult`

::: django_spec_agents.widgets.types.replay_result.ReplayResult

## `widgets.types.replay_status.ReplayStatus`

::: django_spec_agents.widgets.types.replay_status.ReplayStatus

## `widgets.apply_path_outcomes.apply_path_outcomes`

::: django_spec_agents.widgets.apply_path_outcomes.apply_path_outcomes

## `widgets.actions.run_widget_action.run_widget_action`

::: django_spec_agents.widgets.actions.run_widget_action.run_widget_action

## `widgets.actions.bind_actions.bind_actions`

::: django_spec_agents.widgets.actions.bind_actions.bind_actions

## `widgets.actions.surface_actions.surface_actions`

::: django_spec_agents.widgets.actions.surface_actions.surface_actions

## `widgets.actions.types.action_binding.ActionBinding`

::: django_spec_agents.widgets.actions.types.action_binding.ActionBinding

## `widgets.actions.types.action_result.ActionResult`

::: django_spec_agents.widgets.actions.types.action_result.ActionResult

## `widgets.actions.types.action_status.ActionStatus`

::: django_spec_agents.widgets.actions.types.action_status.ActionStatus

## `widgets.actions.types.action_consent.ActionConsent`

::: django_spec_agents.widgets.actions.types.action_consent.ActionConsent

## `widgets.actions.types.bound_actions.BoundActions`

::: django_spec_agents.widgets.actions.types.bound_actions.BoundActions

## `widgets.actions.types.bind_status.BindStatus`

::: django_spec_agents.widgets.actions.types.bind_status.BindStatus

## `widgets.recipe.RecipeEvaluator`

::: django_spec_agents.widgets.recipe.RecipeEvaluator

## `widgets.recipe.probe_shape`

::: django_spec_agents.widgets.recipe.probe_shape

## `widgets.recipe.ShapeIssue`

::: django_spec_agents.widgets.recipe.ShapeIssue

## `widgets.recipe.PathOutcome`

::: django_spec_agents.widgets.recipe.PathOutcome

## `widgets.recipe.RecipeError`

::: django_spec_agents.widgets.recipe.RecipeError

## `widgets.recipe.RecipeErrorCode`

::: django_spec_agents.widgets.recipe.RecipeErrorCode

## `widgets.recipe.same_value`

::: django_spec_agents.widgets.recipe.same_value

## `widgets.recipe.parse_recipe`

::: django_spec_agents.widgets.recipe.parse_recipe

## `widgets.recipe.dump_recipe`

::: django_spec_agents.widgets.recipe.dump_recipe

## `widgets.recipe.recipe_schema`

::: django_spec_agents.widgets.recipe.recipe_schema

## `widgets.recipe.resolve_parameters`

::: django_spec_agents.widgets.recipe.resolve_parameters

## `widgets.recipe.resolve_arguments`

::: django_spec_agents.widgets.recipe.resolve_arguments

## `widgets.recipe.Recipe`

::: django_spec_agents.widgets.recipe.Recipe

## `widgets.recipe.RecipeCall`

::: django_spec_agents.widgets.recipe.RecipeCall

## `widgets.recipe.RecipePath`

::: django_spec_agents.widgets.recipe.RecipePath

## `widgets.recipe.RecipeParameter`

::: django_spec_agents.widgets.recipe.RecipeParameter

## `widgets.recipe.ParameterKind`

::: django_spec_agents.widgets.recipe.ParameterKind

## Call limits

How many calls a recipe may have: `DEFAULT_CALL_LIMIT` (8) is the `call_limit` of
`compile_recipe` unless you pass one, and `MAX_CALL_LIMIT` (50) is the most it takes and the most
a stored recipe holds.

::: django_spec_agents.widgets.recipe.types.default_call_limit.DEFAULT_CALL_LIMIT

::: django_spec_agents.widgets.recipe.types.max_call_limit.MAX_CALL_LIMIT

## `widgets.compiler.compile_recipe`

::: django_spec_agents.widgets.compiler.compile_recipe

## `widgets.compiler.CompiledRecipe`

::: django_spec_agents.widgets.compiler.CompiledRecipe

## `widgets.compiler.CompileStatus`

::: django_spec_agents.widgets.compiler.CompileStatus
