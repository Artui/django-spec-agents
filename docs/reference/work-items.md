# Work items

Work queued for a named agent. See [Work items](../work-items.md) for the narrative. The first
five import from `django_spec_agents.work_items`.

## `AbstractWorkItem`

::: django_spec_agents.work_items.AbstractWorkItem

## `WorkQueue`

::: django_spec_agents.work_items.WorkQueue

## `WorkSource`

::: django_spec_agents.work_items.WorkSource

## `WorkState`

::: django_spec_agents.work_items.WorkState

## `WorkRefusedError`

::: django_spec_agents.work_items.WorkRefusedError

## Queueing and running

These need the `[specs]` extra, so each is imported from its module, never from the package.

### `enqueue_work`

::: django_spec_agents.work_items.enqueue_work.enqueue_work

### `run_work_item`

::: django_spec_agents.work_items.run_work_item.run_work_item

### `settle_stranded_work`

::: django_spec_agents.work_items.settle_stranded_work.settle_stranded_work

### `DelegationToolset`

::: django_spec_agents.work_items.delegation_toolset.DelegationToolset
