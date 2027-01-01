# Named agents

A persistent agent that acts as itself. See [Named agents](../named-agents.md) for the
narrative. The first eight import from `django_spec_agents.named_agents`.

## `AbstractNamedAgent`

::: django_spec_agents.named_agents.AbstractNamedAgent

## `NamedAgentPolicy`

::: django_spec_agents.named_agents.NamedAgentPolicy

## `NamedAgentScanning`

::: django_spec_agents.named_agents.NamedAgentScanning

## `InstructionsScanner`

::: django_spec_agents.named_agents.InstructionsScanner

## `InstructionsScanResult`

::: django_spec_agents.named_agents.InstructionsScanResult

## `AgentIdentityResolver`

::: django_spec_agents.named_agents.AgentIdentityResolver

## `MAX_HANDLE_LENGTH`

::: django_spec_agents.named_agents.MAX_HANDLE_LENGTH

## `MAX_INSTRUCTIONS_LENGTH`

::: django_spec_agents.named_agents.MAX_INSTRUCTIONS_LENGTH

## Acting as one

These need the `[specs]` extra, so each is imported from its module, never from the package.

### `act_as_named_agent`

::: django_spec_agents.named_agents.act_as_named_agent.act_as_named_agent

### `resolve_named_agent`

::: django_spec_agents.named_agents.resolve_named_agent.resolve_named_agent

### `named_agent_principals`

::: django_spec_agents.named_agents.named_agent_principals.named_agent_principals

### `disable_unsponsored_agents`

::: django_spec_agents.named_agents.disable_unsponsored_agents.disable_unsponsored_agents

### `CharterGuard`

::: django_spec_agents.policy.charter.charter_guard.CharterGuard

## The agent users app

The opt-in `django_spec_agents.contrib.agent_users` app. Add it to `INSTALLED_APPS` and run
`migrate`.

::: django_spec_agents.contrib.agent_users.models.AgentUser

::: django_spec_agents.contrib.agent_users.agent_user_resolver.AgentUserResolver
