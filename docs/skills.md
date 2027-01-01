# User skills

A user skill is a named set of model instructions that a person writes and keeps in the
database, rather than a `SKILL.md` file shipped with the code. The package gives you
the model's fields, a policy protocol, and functions that read and write skills through
that policy. You bring the concrete model, its tenant relation, its migration and the
policy. No concrete skill model ships in the package, and no default policy.

This page covers the storage and the rules. Offering stored skills to the agent and to
the browser's palette is a transport's job.

## The model

Subclass `AbstractSkill` and add whatever scopes a skill in your project. That can be an
organisation, a workspace, or the user alone:

```python
from django.conf import settings
from django.db import models
from django.db.models import F, Q

from django_spec_agents.skills import AbstractSkill, SkillPolicy


class Skill(AbstractSkill):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE
    )

    @classmethod
    def skill_policy(cls) -> SkillPolicy["Skill"]:
        return PersonalFirstPolicy()


class PersonalFirstPolicy:
    def visible(self, request):
        return Skill.objects.filter(Q(owner=request.user) | Q(owner=None)).order_by(
            F("owner").asc(nulls_last=True), "pk"
        )

    def can_write(self, request, skill):
        if skill.owner_id is None:
            return request.user.is_staff
        return skill.owner_id == request.user.pk

    def new_skill(self, request):
        return Skill(owner=None if request.user.is_staff else request.user)
```

`AbstractSkill` holds the fields every consumer needs:

| Field | Meaning |
| --- | --- |
| `name` | The kebab-case `/token` the palette and the agent share, at most 64 characters |
| `description` | What the skill is for, at most 1024 characters |
| `body` | The instructions, at most 20,000 characters |
| `user_invocable` | Whether a person may pick it; SKILL.md's `user-invocable` |
| `model_invocable` | Whether the model may load it; the negation of SKILL.md's `disable-model-invocation` |
| `enabled` | Off means it neither shows nor shadows |
| `created_by`, `created_at`, `updated_at` | Who wrote it, and when |

The package puts no uniqueness constraint on `name`, because two scopes may each hold
a skill of the same name. Add the constraint that fits your scopes, such as one name per
owner.

## The policy

`SkillPolicy` is three methods, and every function below goes through them:

- `visible(request)` returns every skill the caller may see, disabled ones too, in
  precedence order. The first skill of a name wins, so ordering personal skills before
  company ones lets a personal skill shadow a company one.
- `can_write(request, skill)` decides whether the caller may save `skill`, which is
  either a new unsaved one or an existing row.
- `new_skill(request)` returns the unsaved skill a create writes to, with its scope
  already set.

### Reserving the names of code-registered skills

A stored skill shares its `/token` with skills registered in code, such as a transport's
own. To keep a stored skill from taking one of those names, give the policy a fourth
method, `reserved_names(request)`, which returns the names no stored skill may take. A
policy that has it satisfies `ReservedSkillNames`:

```python
class TenantSkillPolicy:
    ...

    def reserved_names(self, request):
        return {"summarize", "translate"}
```

`create_skill`, `import_skill_md` and a rename through `update_skill` then raise
`InvalidSkillError` for a reserved name, so the skill tools and an editor endpoint refuse
it the same way. So does sharing a skill through `change_skill_scope`. A skill that already holds a name reserved since it was stored can still
be edited. A policy without the method reserves nothing, and the bundled `create-skill`
is never reserved, so a stored skill may shadow it. Write it as a sync method: an
[async one](#hooks-are-sync) refuses each of those writes.

### Scanning what users write

A skill's description and body are text a user wrote that reaches the model. To check
them for prompt injection, credential exfiltration, hidden HTML comments and invisible
characters, give the policy a `scanner` attribute holding `pydantic-ai-harness`'s
`ArtifactScanner`. A policy that has it satisfies `SkillScanning`:

```python
from pydantic_ai_harness import ArtifactScanner


class TenantSkillPolicy:
    scanner = ArtifactScanner()
    ...
```

The scanner comes with the `[harness]` extra (`pip install "django-spec-agents[harness]"`).
The package never imports it itself: your policy does, so an install without the extra
loads nothing of the harness. Any object with the same `scan(content, *, source)` method,
`SkillScanner`, works in its place, such as an `ArtifactScanner` with `extra_patterns`.

With a scanner set:

- `create_skill`, `update_skill` and `import_skill_md` scan the cleaned description and
  body, and raise `InvalidSkillError` with `field` set to the first one flagged. The
  message names the threats and patterns found, never the flagged text, so the skill
  tools can send it back to the model to retry. A refused update leaves the row as it was.
  An update scans the new draft, not the row as stored, so it can
  repair a flagged row. `change_skill_scope` scans the stored text when it shares a skill.
- A stored row the scanner flags is left out of what `StoredSkills` offers a run and of
  what the `list_skills` tool lists. That covers rows written before the scanner was set,
  or under older patterns. It still holds its name, so the company skill of the same name
  is not offered in its place, and the bundled `create-skill` stays hidden behind a
  flagged stored `create-skill`. `list_visible_skills` and `resolve_skill` still return
  it, so an editor shows it and `update_skill` or `disable_skill` can fix it.

A policy without the attribute, or with `scanner = None`, scans nothing. `scan` is sync: an
[async one](#hooks-are-sync) counts every text as flagged.

### Labelling a skill personal or shared

A transport that lists skills for an editor can show whose each one is. To tell it, give
the policy a `scope(request, skill)` method returning `"personal"` for a skill one person
holds, which for most callers is their own, and `"shared"` for one a wider scope holds, such as
a company skill. A
policy that has it satisfies `SkillScoping`, and the values are the `SkillScope` literal:

```python
class TenantSkillPolicy:
    ...

    def scope(self, request, skill):
        return "shared" if skill.owner_id is None else "personal"
```

django-ag-ui's skill editor, from 0.91.0, carries it as each entry's `scope` key. The method is
optional, and a policy without it labels nothing: the editor then leaves the key out.
`scope` is a protocol of its own rather than a fourth `SkillPolicy` method because a
protocol has no optional members, so a policy written before it still satisfies
`SkillPolicy` under a type checker. On its own it changes nothing in this package. With
`place`, below, it is what a change of scope starts from, and the `list_skills` tool adds it
to each skill. Write it as a sync method: an [async one](#hooks-are-sync) labels nothing and
moves nothing.

### Moving a skill between personal and shared

The scope of a skill is held in your own columns, so your policy has to set them. Give it a
`place(request, skill, scope)` method beside `scope`, and it satisfies `SkillPlacing`:

```python
from django_spec_agents.skills import InvalidSkillError


class PersonalFirstPolicy:
    ...

    def scope(self, request, skill):
        return "shared" if skill.owner_id is None else "personal"

    def place(self, request, skill, scope):
        if scope == "shared":
            skill.owner = None
            return
        creator = skill.created_by
        if creator is None or not creator.is_active:
            raise InvalidSkillError(
                "Nobody would see this skill, so turn it off instead.", field="scope"
            )
        skill.owner = creator
```

`place` is handed a copy that nothing has saved, and sets the columns that put it in `scope`.
It saves nothing itself, and changes nothing but the scope. With it, `change_skill_scope`
moves a stored skill, and `create_skill` takes a `scope`. Write it as a sync method: an
[async one](#hooks-are-sync) has every write that asks for a scope refused.

With `place`, let `scope` describe where the row is, not whose it is to the caller. If it calls a
colleague's personal skill `"shared"`, an admin who shares that skill gets it back unchanged,
since a skill already in the scope asked for is not moved.

Who gets a skill that is taken back is `place`'s to decide. The example gives it to the person
in `created_by`, whoever takes it back, so an admin cannot keep a colleague's skill by
unsharing it. It refuses when that person is gone, since nobody would see the result. Where a
person can leave an organisation and keep an account, refuse for that too.

A skill taken back can meet a personal one of the same name. With `name_taken`, below, the
refusal then tells the admin that its creator has a personal skill of that name, a disabled one
included.

### Refusing a name that is taken

The package puts no constraint on `name`, so give the policy a `name_taken(request, skill)`
method to have a second skill of one name in one scope refused with a reason. A policy that
has it satisfies `SkillNaming`:

```python
class PersonalFirstPolicy:
    ...

    def name_taken(self, request, skill):
        same = Skill.objects.filter(owner=skill.owner, name=skill.name)
        return same.exclude(pk=skill.pk).exists()
```

A create, a rename and a change of scope ask it after `can_write`, and raise
`InvalidSkillError` with `field="name"`. An update that keeps the name does not ask, so a
duplicate stored earlier can still be edited. If you read from a replica, query the write
database in `name_taken`: a replica that lags can still answer that a taken name is free. Write
it as a sync method: an [async one](#hooks-are-sync) refuses each of those writes.

Two requests can take one name at the same moment, and both are told that it is free. Only a
constraint in the database stops the second. Add one for each scope:

```python
class Skill(AbstractSkill):
    ...

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "name"], name="one_personal_skill_per_name"),
            models.UniqueConstraint(
                fields=["name"], condition=Q(owner=None), name="one_company_skill_per_name"
            ),
        ]
```

When the constraint refuses a save, `name_taken` is asked again. If it now says yes, the
caller gets the same `InvalidSkillError`, and otherwise the `IntegrityError` is raised as it
is. Leave the constraint immediate: a deferred one is checked at the commit, where this cannot
catch it.

### Saying who manages a skill

A skill your company wrote for its customers can say so. Give the policy a `managed(request, row)`
method that returns a `Managed`, whose `by` is the name to show, as in "Managed by Northwind", or
`None` for an ordinary skill. A policy that has it satisfies `SkillManaging`:

```python
from django_spec_agents import Managed


class TenantSkillPolicy:
    ...

    def managed(self, request, row):
        return Managed(by="Northwind") if row.owner_id is None else None
```

It is a label and locks nothing: `can_write` decides every edit, so refuse the edit there too if
the person may not change the skill. `can_write` also decides who may turn the skill off, and
`disable_skill` turns it off for everyone who sees the row. To let one person replace a managed
skill, list their own skills first in `visible`: a skill of theirs with the same name then wins for
them alone, and deleting it brings the managed one back.

`by` is all a label needs. Three more fields are optional:

```python
from django_spec_agents import Managed, ManagedLink

Managed(
    by="Northwind",
    reason="Customer Success keeps it up to date with each release.",
    link=ManagedLink(url="https://help.example.com/templates", label="About templates"),
    custom={"templateId": "renewal-brief-3"},
)
```

- `reason` is a sentence or two of plain text: why, or what to do to have the row changed.
- `link` says where to read more. Its `url` is absolute, `https:` or `http:`, and its `label` is
  not blank. `who_manages` checks both. It leaves out a link that breaks either rule and logs an
  error, which does not repeat the `url`, and the rest of the label stays.
- `custom` holds your own keys for your page, as JSON values. It is handed on as you gave it, to
  everyone who sees the row, so put nothing secret in it.

`by`, `reason` and the link's texts may be lazily translated. `who_manages` reads them in the
language active when it is called.

Nothing in this package asks `managed`. A transport reads it with
`who_manages(policy, request, skill)`, for a skill or a [widget](widgets.md#who-manages-a-widget).
It asks once for each row, so in a list read the answer off the row, or off what `visible` already
fetched. Write `managed` as a sync method: with an [async one](#hooks-are-sync) every row is an
ordinary one.

### A policy without these methods

A policy without one of these methods, or where it is `None`, works as it did before they existed.

### Hooks are sync

These methods are sync: write each with `def`. They are asked during a save, or once for each row,
and may query the database. For an `async def` one, the package logs an error that names the
method, and does what is safe without its answer:

| Async hook | What happens |
| --- | --- |
| `reserved_names`, `name_taken` | a write that asks it is refused: `InvalidSkillError` with `field="name"` |
| `place` | a write that asks for a scope is refused: `InvalidSkillError` with `field="scope"`; the tools still name the scope of a skill |
| `scope` | the same refusal, and the tools name no scope |
| the scanner's `scan` | every text counts as flagged, so a write is refused and no stored skill is offered |
| `managed` | the row has no label |

## Reading and writing

Every function takes the policy and the request:

```python
from django_spec_agents.skills import SkillDraft, create_skill, list_visible_skills

policy = Skill.skill_policy()
create_skill(policy, request, SkillDraft("triage", "Sort the inbox.", "Read, then sort."))
list_visible_skills(policy, request)
```

- `list_visible_skills` returns the caller's enabled skills, one per name.
  `resolve_skill` returns the one a name reaches, or `None`. A disabled skill shadows
  nothing, so disabling a personal skill brings back the company one of the same name.
- `create_skill`, `update_skill`, `disable_skill`, `enable_skill` and `change_skill_scope`
  write. Each one asks `can_write` and raises `SkillWriteRefusedError` when the policy
  refuses. That error is a Django `PermissionDenied`. A create asks about the new skill. An
  update, a disable and an enable ask twice, once about the row as stored and once about the
  result.
- Every write to a stored skill reads its row again under a lock, on the database that
  `router.db_for_write` names, and judges and saves what it read. The instance you pass only
  names the row and is left as it was, so use the one that is returned. A write from an
  instance read before a move or an edit does not undo either, and one for a deleted row
  raises the model's `DoesNotExist` and inserts nothing.
- A name that is not kebab-case raises `InvalidSkillError`. So do a blank or oversized
  description or body. A create or an enable by a caller who already sees
  `MAX_VISIBLE_SKILLS` (100) enabled skills raises `SkillLimitError`, a subclass of it. An
  enable asks `can_write` before it counts the cap, so a refused caller sees the refusal.
- `InvalidSkillError.field` names the field that broke the rule: `name`,
  `description`, `body` or `scope`, and from a `SKILL.md` also `user_invocable` or
  `model_invocable`. It is `None` when no one field is at fault, as for the visible-skill
  cap, an unsupported frontmatter key or a malformed frontmatter. Build the error without
  `field` and it is `None`, so existing callers are unaffected.
- `list_visible_skills` stops at `MAX_VISIBLE_SKILLS`, in the policy's order, because its
  list is the catalog that reaches the model. A create can be admitted while other
  callers already see the cap, for example when staff add a company skill that a member
  with many personal skills also sees. The list still holds, and since personal skills
  come first in the policy's order, the member's own skills and their shadows survive the
  cut.

A plain `skill.save()`, in the Django admin or a script, skips every check on this page:
`can_write`, `place`, `name_taken`, the reserved names and the scanner. Go through these
functions wherever a person is writing.

### Sharing a skill and taking it back

```python
from django_spec_agents.skills import change_skill_scope

change_skill_scope(policy, request, skill, "shared")
change_skill_scope(policy, request, skill, "personal")
```

It needs a policy with [`place`](#moving-a-skill-between-personal-and-shared), and raises
`InvalidSkillError` with `field="scope"` without one. The row keeps its id, its text, its
flags, `enabled` and `created_by`, so a disabled skill moves too and stays off. Asking for the
scope a skill already has changes nothing. The checks run in this order:

| Asked | To share | To take back |
| --- | --- | --- |
| `can_write` of the stored row | yes | yes |
| `place` | yes | yes |
| `can_write` of the result | yes | no |
| the reserved names | yes | no |
| `name_taken` of the result | yes | yes |
| the scanner, on the stored text | yes | no |

Taking a skill back asks less on purpose. The result may be somebody else's personal skill,
which the caller may not write, and a reserved name or a flagged text must not keep a skill in
the wider scope.

`create_skill(policy, request, draft, scope="personal")` picks the scope of a new skill.
Without `scope` it goes where `new_skill` puts it. `place` runs after `created_by` is set, and
`can_write` then judges the result.

A move does not count `MAX_VISIBLE_SKILLS`, so sharing a skill can take a colleague past it, as
creating a shared one can.

Descriptions are stripped, and bodies lose their leading and trailing blank lines and
take LF line endings. The harness's `Skills` loads a `SKILL.md` the same way.

## SKILL.md

`export_skill_md(skill)` writes a skill as a `SKILL.md`. `import_skill_md(policy,
request, text)` creates one from a `SKILL.md`, through `create_skill` and so through
`can_write`. `parse_skill_md(text)` only reads it, into a `SkillDraft`. The trip is
lossless: an exported skill imports to the same name, description, body and flags. The
harness's `Skills` loads the exported file to the same fields too, from a directory
named after the skill. `enabled` and the scope are not part of the file.

The import reads a strict subset of YAML: one-line entries for `name`, `description`,
`user-invocable` and `disable-model-invocation`. A value may be plain, single-quoted or
double-quoted. Any other field, such as `allowed-tools`, raises `InvalidSkillError`, and
so does a multi-line value. Dropping either one silently would lose part of the file.

## Offering stored skills to the agent

Pass `StoredSkills` in the per-run `capabilities=`, built for the request the run serves:

```python
from django_spec_agents.skills import StoredSkills

capabilities = [StoredSkills(Skill.skill_policy(), request, authoring=True)]
```

On every run it reads the caller's visible skills through the policy, and offers each
enabled skill with `model_invocable` set as a deferred capability. The capability's id is
the skill's name. Until the model calls `load_capability` with that id, it sees only the
name and the description. After that, the body joins its instructions. A skill created or
changed between two runs is offered on the next run, with no agent rebuild.

A skill grants nothing. It has no tools, and it cannot lift an approval. With the tool
guard enabled, a destructive tool waits for approval, and the policy's `can_write` refuses
a write, whatever a body says.

`authoring=True` adds `build_skill_tools`' five tools:

| Tool | Gated | Does |
| --- | --- | --- |
| `list_skills` | no | the visible skills: name, description, the two flags, `writable`, and `scope` where the policy has `place`. No body |
| `create_skill` | yes | `create_skill` with the name, description, body and flags given, and a `scope` where the policy has `place` |
| `update_skill` | yes | replaces the draft of the enabled skill the caller reaches by name |
| `disable_skill` | yes | `disable_skill` on that skill |
| `enable_skill` | yes | `enable_skill` on the first disabled skill of that name the policy yields |

The four writes carry the destructive marker, so when the tool guard is enabled `ToolGuard`
defers them for approval and the approval card shows the body. `ToolGuardConfig.enabled`
is off by default, and with it off the writes run at once, so pair `authoring=True` with
`ToolGuardConfig(enabled=True)`. A draft that breaks a rule is sent back to the model to
retry. A write the policy refuses is reported to the model as text, and nothing changes,
and so is a create or an enable by a caller at `MAX_VISIBLE_SKILLS`: a retry cannot clear it. A
skill deleted while the call was under way is reported too.

Where the policy has [`place`](#moving-a-skill-between-personal-and-shared), `create_skill`
takes an optional `scope`, so the approval card shows it, and its answer names the scope the
skill got. The model is told to always send it, and to choose `shared` only when the user asked
for that. No tool shares or takes back a stored skill: that is for a person to do.

To react to a write, such as refreshing an open page, pass `on_write`, to `StoredSkills` or
`build_skill_tools`. It is called with the saved skill after each create, update, disable and
enable, in the thread and transaction of the write, so a `transaction.on_commit` it registers
runs once the write commits. A refusal, the cap, a broken draft and an unknown name call
nothing. The package connects no signal for this. The row is saved before it runs, so an exception it raises fails the tool call
but keeps the write: keep it cheap, and catch inside it what may fail.

It also adds the bundled `create-skill` skill, which interviews the user, drafts a name,
description and body, and calls `create_skill`. A visible stored skill named `create-skill`
replaces the bundled one, by the same rule that lets a personal skill replace a company one.

**A [named agent](named-agents.md)'s run is offered `list_skills` alone.** `can_write` is asked
about the person on the request, never about the agent, so the four writes are left out of any run
whose `ctx.deps.chain`, or whose principal's own, is not empty, and so is the bundled
`create-skill`. The stored skills are offered as in any run. `writable` still answers for the
person: it says what they may change themselves, not what the agent may. This holds for
`build_skill_tools` mounted on its own too.

In an [impersonated run](impersonation.md) the tools follow the request they were built with, not
`principal`. Built with the actor's request, they list and write the actor's skills, not the
subject's.

## Refusing a model with no policy at startup

No setting names your model. Your code holds it and passes `Skill.skill_policy()` to
every function, and to a transport as a constructor argument. To have startup refuse a
model with no policy, add the package's opt-in app to `INSTALLED_APPS`:

```python
INSTALLED_APPS = [
    ...,
    "django_spec_agents",
    "myproject.skills",
]
```

The app registers a Django system check that walks the app registry for every installed
model subclassing `AbstractSkill`, so `manage.py check`, `runserver` and `migrate` fail
when one of them is unguarded. An abstract layer has no table and is not checked.

| Id | When |
| --- | --- |
| `django_spec_agents.E001` | An installed `AbstractSkill` subclass's `skill_policy()` returns `None`, which is `AbstractSkill`'s default |

The app has no models and no migrations. Its label, `django_spec_agents`, does not clash
with the store app's label, `django_spec_agents_store`. A project that has no skills
leaves the app out, and nothing changes for it.

Import `django_spec_agents.skills` once the app registry is ready, for example from a
`models.py`, a view or a policy, because it defines an abstract model.
