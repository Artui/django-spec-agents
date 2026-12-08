# Guides

A guide is a named set of operator instructions that ships with the code: how to do one
task well in your project, such as "open the week view before moving a slot". It is a
`SKILL.md` file in an app's `guides/` directory, or a `Guide` declared in Python. The
model sees a guide's name and description and loads its body when the task comes up, or
the run loads it up front on the routes it names. A guide is an instruction, never a
grant: it has no tools and cannot lift an approval.

Guides are not [user skills](skills.md). A user skill is written by a person and stored
in the database; a guide is written by the operator and deployed with the code.

## Writing a guide

A guide is a directory named after it, holding a `SKILL.md`:

```text
myapp/guides/move-slot/SKILL.md
```

```markdown
---
name: move-slot
description: Use when moving a slot on the agenda. Open the week view first.
metadata:
  django-spec-agents.routes: "agenda agenda.*"
  django-spec-agents.tools: "navigate_to_route move_slot"
  django-spec-agents.auto-load: "true"
---

Open the week view before you move a slot, then drag it on the grid.
```

`parse_guide_md` reads `name`, `description`, `license`, `compatibility` and, under
`metadata`, three keys, each a space-separated string:

| Key | Means |
| --- | --- |
| `django-spec-agents.routes` | the route ids the guide is for; `*` stands for one whole dot-segment, so `*.*.changelist` matches `admin.auth.changelist` but not `admin.auth.user.changelist`. With none, the guide is offered on every route and never auto-loads |
| `django-spec-agents.tools` | tool names, matched exactly; the guide is offered only when the run has every one |
| `django-spec-agents.auto-load` | `"true"` or `"false"` (the default): load the body up front on a matching route. It needs `routes` |

Other `metadata` keys are ignored, except ones starting with `django-spec-agents.`, which
are refused so a typo cannot pass unnoticed. The trigger goes in `description`: the parser
refuses `when_to_use`, `allowed-tools` (which reads as a grant), `user-invocable` and
`disable-model-invocation`. Values are one-line scalars, as `parse_skill_md` reads them.
A plain `SKILL.md` with no guide metadata reads as a guide offered everywhere.
`parse_skill_md` itself still refuses `metadata`.

A guide in Python is a `Guide`:

```python
from django_spec_agents.guides import Guide

MOVE_SLOT = Guide(
    name="move-slot",
    description="Use when moving a slot on the agenda.",
    body="Open the week view before you move a slot.",
    routes=("agenda",),
    tools=("move_slot",),
    auto_load=True,
)
```

## Loading guides

`load_app_guides()` reads every installed app's `guides/` directory, in `INSTALLED_APPS`
order and by name within an app. `load_guides(directory)` reads one directory. A
`SKILL.md` that does not parse, a guide whose name is not its directory's, and two guides
of one name all raise `InvalidGuideError`. Load once, at startup, and combine with the
guides you declare in code:

```python
from django_spec_agents.guides import load_app_guides

GUIDES = (*load_app_guides(), MOVE_SLOT)
```

## Offering guides to a run

Build `Guides` per request and pass it in the run's `capabilities=`. Put
`loaded_instructions()` in the run's instructions:

```python
from django_spec_agents.guides import Guides

guides = Guides(
    GUIDES,
    request,
    tool_names=tool_names,
    route=route_id,
    visible=lambda request, guide: request.user.is_staff or guide.name != "staff-only",
)
capabilities = [guides]
instructions = guides.loaded_instructions()
```

`tool_names` is required: it is every tool name the run has (registry, spec, connector and
client tools), which a capability cannot read for itself. `None` withholds every guide
that names a tool. `visible` refusing the caller withholds a guide. It is called
synchronously, once per guide, when `Guides` is built: in an async view, build `Guides`
through `sync_to_async` or resolve `request.user` first. Then `select_guides`
decides:

- a guide naming a tool missing from `tool_names` is withheld;
- with a `route`, a routed guide none of whose routes match is withheld;
- with no `route`, routed guides are offered and none auto-loads;
- the route-matched auto-load guides are walked in declared order, and each whose text,
  `# Guide: <name>` and its body, fits what is left of `budget` (in characters, default
  `DEFAULT_GUIDE_BUDGET`, 8,000) is loaded. A guide that does not fit goes to the catalog
  whole, and the walk goes on. A loaded guide is not in the catalog.

Each guide in the catalog is a deferred capability whose id is its name: the model sees
the name and description, and the body after it calls `load_capability`.

## A stored skill of a guide's name

Two capabilities of one id make a run raise `UserError`. Pass the guide names to
`StoredSkills(exclude=)` so a stored skill of one of those names is left out of the run,
with a logged warning:

```python
from django_spec_agents.skills import StoredSkills

skills = StoredSkills(policy, request, exclude=[guide.name for guide in GUIDES])
```

## Checking guides at startup

`check_guides(guides, *, tool_names, reserved_names=(), budget=...)` returns Django check
`Error`s. It is not registered for you, since only the host knows its tools: register it
with the names every registry, spec and declared client tool provides, and the names of
its code-registered skills.

```python
from django.core import checks

from django_spec_agents.guides import check_guides


@checks.register
def guides_check(app_configs, **kwargs):
    return check_guides(GUIDES, tool_names=tool_names, reserved_names=skill_names)
```

| Id | Means |
| --- | --- |
| `django_spec_agents.E004` | a guide names a tool missing from `tool_names` |
| `django_spec_agents.E005` | a guide's name is in `reserved_names` or is the bundled `create-skill` |
| `django_spec_agents.E006` | an auto-load guide's text is over `budget`, so it never auto-loads |

## Reference

### `Guide`

::: django_spec_agents.guides.Guide

### `parse_guide_md`

::: django_spec_agents.guides.parse_guide_md

### `load_guides`

::: django_spec_agents.guides.load_guides

### `load_app_guides`

::: django_spec_agents.guides.load_app_guides

### `Guides`

::: django_spec_agents.guides.Guides

### `select_guides`

::: django_spec_agents.guides.select_guides

### `GuideSelection`

::: django_spec_agents.guides.GuideSelection

### `GuideCapability`

::: django_spec_agents.guides.GuideCapability

### `DEFAULT_GUIDE_BUDGET`

::: django_spec_agents.guides.DEFAULT_GUIDE_BUDGET

### `check_guides`

::: django_spec_agents.guides.check_guides

### `InvalidGuideError`

::: django_spec_agents.guides.InvalidGuideError
