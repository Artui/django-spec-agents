# Guides

A guide is a named set of operator instructions that ships with the code: how to do one
task well in your project, such as "open the week view before moving a slot". It is a
`SKILL.md` file in an app's `guides/` directory, or a `Guide` declared in Python. The
model sees a guide's name and description and loads its body when the task comes up, or
the run loads it up front on the routes it names. A guide is an instruction, never a
grant: it has no tools and cannot lift an approval.

Guides are not [user skills](skills.md). A user skill is written by a person and stored
in the database; a guide is written by the operator and deployed with the code.

A guide is operator instruction: how to do a task in your project. Reference content, such
as help-centre articles or a product manual, belongs behind a tool the model calls when it
needs a passage, not in a guide, whose name and description ride every run.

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

Every other `metadata` key is the host's, kept on `Guide.metadata` as `(key, value)`
pairs in file order, so a host's `visible` can read it without parsing the file again (see
[Offering guides to a run](#offering-guides-to-a-run)). A key starting with
`django-spec-agents.` that is not one of the three is refused, so a typo cannot pass
unnoticed. The trigger goes in `description`: the parser refuses `when_to_use`,
`allowed-tools` (which reads as a grant), `user-invocable` and
`disable-model-invocation`. Values are one-line scalars, as `parse_skill_md` reads them:
lists and nested maps are refused, so write a list as one space-separated line, and every
metadata entry sits at the first entry's indentation.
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

A `Guide` built in Python is checked for its routes and `auto_load` only: the kebab-case
name and the length limits a parsed `SKILL.md` meets are not applied to it.

## Loading guides

`load_app_guides(apps=None)` reads installed apps' `guides/` directories, in
`INSTALLED_APPS` order and by name within an app. Pass the labels of the apps that ship
your guides: with `apps=None` it reads every installed app, third-party ones included, and
a package that ships an unrelated `guides/*/SKILL.md` (an agent skill with
`allowed-tools`, say) then fails your startup. An app label that is not installed raises
`LookupError`. `load_guides(directory)` reads one directory. A
`SKILL.md` that does not parse, a guide whose name is not its directory's, and two guides
of one name all raise `InvalidGuideError`. Importing `django_spec_agents.guides` needs a
ready app registry, as `django_spec_agents.skills` does, so load once, from
`AppConfig.ready()` or later, and combine with the guides you declare in code:

```python
from django_spec_agents.guides import load_app_guides

GUIDES = (*load_app_guides(apps=["agenda", "billing"]), MOVE_SLOT)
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
    visible=lambda request, guide: request.user.has_perms(
        dict(guide.metadata).get("requires-permissions", "").split()
    ),
)
capabilities = [guides]
instructions = guides.loaded_instructions()
```

`tool_names` is required: it is every tool name the run has (registry, spec, connector and
client tools), which a capability cannot read for itself. `None` withholds every guide
that names a tool. `visible` refusing the caller withholds a guide; here it reads a
host metadata key, `requires-permissions: "agenda.change_slot"`. It is called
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

The budget covers the auto-loaded bodies only. Every catalog entry's name and description
rides every run, so keep descriptions short once a project has 30 guides or more. There is
no catalog budget, since one would drop guides silently.

`guides.selection` holds the outcome: `loaded`, `catalog`, and `withheld`, a
`WithheldGuide` per guide the run does not offer, in declared order, with its `reason`:
`WithheldReason.NOT_VISIBLE`, `MISSING_TOOLS` (with `missing_tools`, the names the run
lacks) or `ROUTE`. A missing tool is reported before a route miss. A guide over the budget
is in the catalog, so it is not withheld.

Each guide in the catalog is a deferred capability whose id is its name: the model sees
the name and description, and the body after it calls `load_capability`.

## A loaded guide across a route change

A guide the model loaded stays loaded on the thread's later runs when you name it in
`kept=`, the names of the guides this thread already loaded through `load_capability`:

```python
guides = Guides(GUIDES, request, tool_names=tool_names, route=route_id, kept=kept)
```

A kept guide skips the route check only: a missing tool still withholds it, and `visible`
still applies, since it runs first, so a hidden guide is never kept. A kept guide goes to
the catalog, never to `loaded`, and never auto-loads on a route it does not match. Being
registered, pydantic-ai keeps the text it loaded in effect, with no new `load_capability`
call; a loaded guide that is not kept is withdrawn on a route it does not match. Auto-loaded
guides travel in the run's instructions, so they drop on a route change. Reading `kept`
from the thread's history is the transport's job; this package takes the names.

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

The API is in the [reference](reference/guides.md).
