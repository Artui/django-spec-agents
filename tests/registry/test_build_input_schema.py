from __future__ import annotations

import datetime
import enum
import functools
import json
import re
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Annotated, Any, Literal, Union

import annotated_types
import jsonschema
import pytest
from django.db import models
from django.utils import translation
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy
from pydantic import Field
from pydantic_ai import RunContext, Tool

from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.registry.build_input_schema import build_input_schema
from django_spec_agents.types.tool_category import ToolCategory


class _Custom:
    """Module-level marker for the 'unrecognised class falls through' branch."""


# Module-level, so a string reference to it resolves in a tool's globals and
# nowhere else.
_Count = int

_OPAQUE = object()


class _CountTool:
    """A callable instance: `inspect.signature` reads ``type(self).__call__``."""

    def __call__(self, ids: list[Annotated["_Count", "t"]]) -> None:  # noqa: UP037
        del ids


def _count_ids(ids: list[Annotated["_Count", "t"]], limit: int) -> None:  # noqa: UP037
    del ids, limit


def test_primitive_parameters() -> None:
    def fn(
        s: str,
        n: int,
        b: bool,
        f: float,
        none: None = None,
        anything: Any = None,
    ) -> None:
        del s, n, b, f, none, anything

    schema = build_input_schema(fn)
    props = schema["properties"]
    assert props["s"] == {"type": "string"}
    assert props["n"] == {"type": "integer"}
    assert props["b"] == {"type": "boolean"}
    assert props["f"] == {"type": "number"}
    assert props["none"] == {"type": "null"}
    assert props["anything"] == {}
    assert schema["required"] == ["s", "n", "b", "f"]
    assert schema["additionalProperties"] is False
    # Category default is stamped; no x-destructive when not destructive.
    assert schema["x-category"] == "other"
    assert "x-destructive" not in schema


@pytest.mark.parametrize(
    ("kwargs", "stamped", "absent"),
    [
        (
            {"destructive": True, "category": ToolCategory.UI_WRITE},
            {"x-destructive": True, "x-category": "ui_write"},
            "x-confirm",
        ),
        (
            {"destructive": True, "confirm": "Activate this project?"},
            {"x-confirm": "Activate this project?"},
            "x-summary",
        ),
        ({"summary": "Query orders"}, {"x-summary": "Query orders"}, "x-summary-template"),
        (
            {"summary_template": "Query {value}"},
            {"x-summary-template": "Query {value}"},
            "x-summary",
        ),
    ],
    ids=["destructive-and-category", "confirm", "summary", "summary-template"],
)
def test_extensions_are_stamped_only_when_supplied(
    kwargs: dict[str, Any], stamped: dict[str, Any], absent: str
) -> None:
    def fn(value: str) -> None:
        del value

    schema = build_input_schema(fn, **kwargs)
    assert {key: schema[key] for key in stamped} == stamped
    assert absent not in schema


def test_container_types() -> None:
    def fn(
        names: list[str],
        pairs: dict[str, int],
        seen: set[int],
        coords: tuple[int, ...],
    ) -> None:
        del names, pairs, seen, coords

    props = build_input_schema(fn)["properties"]
    assert props["names"] == {"type": "array", "items": {"type": "string"}}
    assert props["pairs"] == {"type": "object"}
    assert props["seen"] == {"type": "array", "items": {"type": "integer"}}
    assert props["coords"]["type"] == "array"


def test_union_types() -> None:
    def fn(
        a: int | None,
        b: str | int,
        c: Union[str, int, None],  # noqa: UP007 — intentional legacy form
    ) -> None:
        del a, b, c

    props = build_input_schema(fn)["properties"]
    assert props["a"] == {"type": "integer", "nullable": True}
    assert "anyOf" in props["b"]
    assert "anyOf" in props["c"]


def test_annotated_parameters_unwrap_to_their_first_argument() -> None:
    # ``eval_str=True`` keeps ``Annotated``; the metadata adds its keys, a plain string none.
    def fn(
        n: Annotated[int, Field(description="How many.", ge=1)],
        tags: list[Annotated[str, "tag"]],
        maybe: Annotated[int | None, Field(le=5)] = None,
        wrapped: Annotated[list[Annotated[int, "i"]], "outer"] = [],  # noqa: B006
        trailing: Annotated[int, "a"] | None = None,
    ) -> None:
        del n, tags, maybe, wrapped, trailing

    props = build_input_schema(fn)["properties"]
    assert props["n"] == {"type": "integer", "description": "How many.", "minimum": 1}
    assert props["tags"] == {"type": "array", "items": {"type": "string"}}
    assert props["maybe"] == {"type": "integer", "nullable": True, "maximum": 5}
    assert props["wrapped"] == {"type": "array", "items": {"type": "integer"}}
    assert props["trailing"] == {"type": "integer", "nullable": True}


def test_a_field_s_numeric_bounds_map_to_their_json_schema_keywords() -> None:
    def fn(
        ratio: Annotated[float, Field(gt=0, lt=1)],
        step: Annotated[int, Field(ge=0, le=10, multiple_of=2)],
    ) -> None:
        del ratio, step

    props = build_input_schema(fn)["properties"]
    assert props["ratio"] == {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1}
    assert props["step"] == {"type": "integer", "minimum": 0, "maximum": 10, "multipleOf": 2}


def test_a_length_bound_takes_the_keyword_of_what_it_bounds() -> None:
    def fn(
        code: Annotated[str, Field(min_length=2, max_length=3)],
        ids: Annotated[list[int], Field(min_length=1, max_length=5)],
        extra: Annotated[dict[str, Any], Field(min_length=0, max_length=4)],
        either: Annotated[int | str, Field(max_length=3)],
    ) -> None:
        del code, ids, extra, either

    props = build_input_schema(fn)["properties"]
    assert props["code"] == {"type": "string", "minLength": 2, "maxLength": 3}
    assert props["ids"] == {
        "type": "array",
        "items": {"type": "integer"},
        "minItems": 1,
        "maxItems": 5,
    }
    assert props["extra"] == {"type": "object", "minProperties": 0, "maxProperties": 4}
    # No ``type`` to say which keyword applies, so the bound is not advertised.
    assert props["either"] == {"anyOf": [{"type": "integer"}, {"type": "string"}]}


def test_a_field_s_title_examples_and_pattern_are_advertised() -> None:
    def fn(
        slug: Annotated[str, Field(title="Slug", examples=["a-b"], pattern="^[a-z-]+$")],
        compiled: Annotated[str, Field(pattern=re.compile("^x"))],
        raw: Annotated[str, re.compile("^y")],
        binary: Annotated[str, Field(pattern=re.compile(b"^z"))],
    ) -> None:
        del slug, compiled, raw, binary

    props = build_input_schema(fn)["properties"]
    assert props["slug"] == {
        "type": "string",
        "title": "Slug",
        "examples": ["a-b"],
        "pattern": "^[a-z-]+$",
    }
    assert props["compiled"] == {"type": "string", "pattern": "^x"}
    assert props["raw"] == {"type": "string", "pattern": "^y"}
    # A bytes pattern has no JSON Schema spelling.
    assert props["binary"] == {"type": "string"}


def test_bare_annotated_types_metadata_maps_as_a_field_s_does() -> None:
    def fn(
        n: Annotated[int, annotated_types.Ge(1)],
        window: Annotated[int, annotated_types.Interval(gt=0, le=9)],
        name: Annotated[str, annotated_types.Len(1, 8)],
    ) -> None:
        del n, window, name

    props = build_input_schema(fn)["properties"]
    assert props["n"] == {"type": "integer", "minimum": 1}
    assert props["window"] == {"type": "integer", "exclusiveMinimum": 0, "maximum": 9}
    assert props["name"] == {"type": "string", "minLength": 1, "maxLength": 8}


def test_field_metadata_reaches_nested_and_merged_annotations() -> None:
    def fn(
        scores: list[Annotated[int, Field(ge=0)]],
        flattened: Annotated[Annotated[int, Field(ge=1)], Field(description="d")],
        later: Annotated[int, Field(ge=1), Field(ge=2)],
        anything: Annotated[Any, Field(description="Free form.")],
    ) -> None:
        del scores, flattened, later, anything

    props = build_input_schema(fn)["properties"]
    assert props["scores"] == {"type": "array", "items": {"type": "integer", "minimum": 0}}
    assert props["flattened"] == {"type": "integer", "minimum": 1, "description": "d"}
    assert props["later"] == {"type": "integer", "minimum": 2}
    assert props["anything"] == {"description": "Free form."}


def test_every_value_carried_serialises_to_json() -> None:
    def fn(
        day: Annotated[datetime.date, Field(ge=datetime.date(2020, 1, 1))],
        amount: Annotated[Decimal, Field(ge=Decimal("0"))],
        price: Annotated[float, Field(le=Decimal("9.99"), gt=0)],
        rate: Annotated[float, Field(examples=[Decimal("1.5")])],
        opaque: Annotated[int, Field(examples=[object()])],
    ) -> None:
        del day, amount, price, rate, opaque

    props = build_input_schema(fn)["properties"]
    json.dumps(props)
    assert props["day"] == {"type": "string", "format": "date"}
    assert props["amount"] == {}
    assert props["price"] == {"type": "number", "exclusiveMinimum": 0}
    assert props["rate"] == {"type": "number", "examples": ["1.5"]}
    assert props["opaque"] == {"type": "integer"}


def test_a_non_finite_bound_or_example_is_left_out() -> None:
    # ``json.dumps`` writes ``NaN``, which JSON does not have; ``allow_nan=False`` refuses it.
    def fn(
        upper: Annotated[float, Field(le=float("inf"), gt=0)],
        lower: Annotated[float, Field(ge=-float("inf"), lt=float("nan"))],
        stepped: Annotated[float, annotated_types.MultipleOf(float("nan"))],
        sample: Annotated[float, Field(examples=[1.5, float("nan")])],
        nested: Annotated[dict[str, Any], Field(examples=[{"x": [float("inf")]}])],
        fine: Annotated[float, Field(examples=[1.5])],
        huge: Annotated[int, Field(le=10**400)],
    ) -> None:
        del upper, lower, stepped, sample, nested, fine, huge

    props = build_input_schema(fn)["properties"]
    json.dumps(props, allow_nan=False)
    assert props["upper"] == {"type": "number", "exclusiveMinimum": 0}
    assert props["lower"] == {"type": "number"}
    assert props["stepped"] == {"type": "number"}
    assert props["sample"] == {"type": "number"}
    assert props["nested"] == {"type": "object"}
    assert props["fine"] == {"type": "number", "examples": [1.5]}
    assert props["huge"] == {"type": "integer", "maximum": 10**400}


def test_a_field_given_as_the_default_reads_as_one_inside_annotated() -> None:
    def fn(
        n: int = Field(ge=1, description="How many."),
        m: int = Field(5, le=9),
        k: Annotated[int, Field(description="K", ge=5)] = Field(3, ge=0),
        tags: list[str] = Field(default_factory=list),  # noqa: B008
        note: str | None = Field(None, title="Note"),
    ) -> None:
        del n, m, k, tags, note

    schema = build_input_schema(fn)
    props = schema["properties"]
    # An omitted ``n`` would reach the tool as a ``FieldInfo``, as ``call`` binds as given.
    assert schema["required"] == ["n"]
    assert props["n"] == {"type": "integer", "minimum": 1, "description": "How many."}
    assert props["m"] == {"type": "integer", "maximum": 9, "default": 5}
    assert props["k"] == {"type": "integer", "description": "K", "minimum": 0, "default": 3}
    assert props["tags"] == {"type": "array", "items": {"type": "string"}}
    assert props["note"] == {"type": "string", "nullable": True, "title": "Note", "default": None}


def test_a_field_default_that_is_not_json_is_left_out() -> None:
    def fn(
        when: datetime.date = Field(datetime.date(2020, 1, 1)),  # noqa: B008
        opaque: Any = Field(_OPAQUE),  # noqa: B008
        ratio: float = Field(float("nan")),
    ) -> None:
        del when, opaque, ratio

    props = build_input_schema(fn)["properties"]
    json.dumps(props, allow_nan=False)
    # JSON mode, as pydantic renders a default.
    assert props["when"] == {"type": "string", "format": "date", "default": "2020-01-01"}
    assert props["opaque"] == {}
    assert props["ratio"] == {"type": "number"}


def test_an_unresolvable_top_level_annotation_raises() -> None:
    # Under postponed annotations, only a nested reference falls back to an empty fragment.
    def fn(x: Nope) -> None:  # noqa: F821
        del x

    with pytest.raises(NameError, match="Nope"):
        build_input_schema(fn)


def test_a_string_reference_nested_in_an_annotation_is_resolved() -> None:
    def fn(
        n: Annotated["int", Field(ge=1)],  # noqa: UP037
        tags: list[Annotated["int", "t"]],  # noqa: UP037
        plain: list["int"],  # noqa: UP037
        aliased: Annotated["_Count", "c"],  # noqa: UP037
    ) -> None:
        del n, tags, plain, aliased

    props = build_input_schema(fn)["properties"]
    assert props["n"] == {"type": "integer", "minimum": 1}
    assert props["tags"] == {"type": "array", "items": {"type": "integer"}}
    assert props["plain"] == {"type": "array", "items": {"type": "integer"}}
    # A module-level name, so the reference resolves in ``fn``'s globals.
    assert props["aliased"] == {"type": "integer"}


def test_a_reference_resolves_in_the_wrapped_function_s_globals() -> None:
    # ``inner`` lives in its own namespace, holding ``_Hidden``, which this module does not.
    namespace: dict[str, Any] = {"_Hidden": int}
    exec("def inner(ids: \"list['_Hidden']\") -> None: ...", namespace)
    inner = namespace["inner"]

    @functools.wraps(inner)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        del args, kwargs

    props = build_input_schema(wrapper)["properties"]
    assert props["ids"] == {"type": "array", "items": {"type": "integer"}}


def _wrapped_in_a_namespace_of_its_own(source: str) -> Callable[..., Any]:
    # ``wrapper`` reads as ``inner`` only through ``__wrapped__``.
    namespace: dict[str, Any] = {"_Hidden": int}
    exec(source, namespace)
    inner = namespace["inner"]

    @functools.wraps(inner)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        del args, kwargs

    return wrapper


def test_a_reference_resolves_in_a_partial_over_a_wrapped_function() -> None:
    wrapper = _wrapped_in_a_namespace_of_its_own(
        "def inner(ids: \"list['_Hidden']\", limit: int = 0) -> None: ..."
    )

    props = build_input_schema(functools.partial(wrapper, limit=1))["properties"]
    assert props["ids"] == {"type": "array", "items": {"type": "integer"}}


def test_a_reference_resolves_in_a_wrapped_call_method() -> None:
    class Tool:
        __call__ = _wrapped_in_a_namespace_of_its_own(
            "def inner(self, ids: \"list['_Hidden']\") -> None: ..."
        )

    props = build_input_schema(Tool())["properties"]
    assert props["ids"] == {"type": "array", "items": {"type": "integer"}}


@pytest.mark.parametrize(
    "fn",
    [_CountTool(), functools.partial(_count_ids, limit=1)],
    ids=["callable instance", "partial"],
)
def test_a_reference_resolves_where_the_signature_does(fn: Any) -> None:
    # A nested reference resolves in the globals ``inspect.signature`` reads, not the module's.
    props = build_input_schema(fn)["properties"]
    assert props["ids"] == {"type": "array", "items": {"type": "integer"}}


def test_a_reference_resolves_in_a_bound_method_s_globals() -> None:
    class Tools:
        def count(self, ids: list[Annotated["_Count", "t"]]) -> None:  # noqa: UP037
            del ids

    props = build_input_schema(Tools().count)["properties"]
    assert props["ids"] == {"type": "array", "items": {"type": "integer"}}


def test_a_callable_with_no_globals_of_its_own_still_registers() -> None:
    # A builtin has no ``__globals__`` anywhere, and nothing to resolve in one.
    assert build_input_schema(divmod)["properties"] == {"x": {}, "y": {}}


def test_an_unresolvable_nested_reference_falls_back_to_an_empty_fragment() -> None:
    def fn(
        missing: list[Annotated["Nope", "t"]],  # noqa: F821, UP037
        broken: list["1 +"],  # noqa: F722
    ) -> None:
        del missing, broken

    props = build_input_schema(fn)["properties"]
    assert props["missing"] == {"type": "array", "items": {}}
    assert props["broken"] == {"type": "array", "items": {}}


def test_var_args_are_skipped() -> None:
    def fn(*args: int, **kwargs: str) -> None:
        del args, kwargs

    schema = build_input_schema(fn)
    assert schema["properties"] == {}
    assert "required" not in schema


def test_array_without_args_falls_back() -> None:
    def fn(items: list) -> None:  # noqa: ANN001 — intentional bare ``list``
        del items

    props = build_input_schema(fn)["properties"]
    assert props["items"] == {"type": "array", "items": {}}


def test_bare_dict_and_unknown_class() -> None:
    def fn(d: dict, custom: _Custom) -> None:  # noqa: ANN001
        del d, custom

    props = build_input_schema(fn)["properties"]
    assert props["d"] == {"type": "object"}
    assert props["custom"] == {}


def test_unknown_origin_yields_empty_fragment() -> None:
    def fn(x: Mapping[str, int]) -> None:
        del x

    props = build_input_schema(fn)["properties"]
    assert props["x"] == {}


def test_no_defaults_omits_required() -> None:
    def fn(a: int = 1) -> None:
        del a

    assert "required" not in build_input_schema(fn)


class TestTheRunContextParameterIsNotAToolArgument:
    """``ctx: RunContext[...]`` is how a tool reaches the acting user, and
    pydantic-ai supplies it. Emitting it as a property would hand a client or
    another model a schema advertising a phantom argument it would have to invent."""

    def test_a_run_context_first_parameter_is_skipped(self) -> None:
        def find_order(ctx: RunContext[AgentDeps], order_id: int) -> None:
            del ctx, order_id

        schema = build_input_schema(find_order)

        assert schema["properties"] == {"order_id": {"type": "integer"}}
        assert schema["required"] == ["order_id"]

    def test_a_run_context_only_tool_advertises_no_arguments(self) -> None:
        def whoami(ctx: RunContext[AgentDeps]) -> None:
            del ctx

        schema = build_input_schema(whoami)

        assert schema["properties"] == {}
        assert "required" not in schema

    def test_a_bare_run_context_annotation_counts(self) -> None:
        def whoami(ctx: RunContext) -> None:  # type: ignore[type-arg]
            del ctx

        assert build_input_schema(whoami)["properties"] == {}

    def test_only_the_first_parameter_is_treated_this_way(self) -> None:
        """A later parameter of the context type is an ordinary, unschematisable argument."""

        def odd(order_id: int, ctx: RunContext[AgentDeps]) -> None:
            del order_id, ctx

        assert set(build_input_schema(odd)["properties"]) == {"order_id", "ctx"}

    def test_a_parameter_merely_named_ctx_is_still_an_argument(self) -> None:
        def fn(ctx: str) -> None:
            del ctx

        assert build_input_schema(fn)["properties"] == {"ctx": {"type": "string"}}


@pytest.mark.parametrize(
    "template",
    ["Query {value}", "{value} and {value}", "No placeholder", "Odd { brace", "{{value}}"],
)
def test_a_template_naming_only_arguments_is_stamped(template: str) -> None:
    def fn(value: str) -> None:
        del value

    assert build_input_schema(fn, summary_template=template)["x-summary-template"] == template


@pytest.mark.parametrize(
    ("template", "unknown"),
    [
        ("Query {missing}", "missing"),
        ("Query {value} as {ctx}", "ctx"),
        ("Query {args}", "args"),
        ("Query {value.attr}", "value.attr"),
        ("Query {}", ""),
    ],
    ids=["missing", "run-context", "var-positional", "attribute", "empty"],
)
def test_a_placeholder_naming_no_argument_is_refused(template: str, unknown: str) -> None:
    def fn(ctx: RunContext[AgentDeps], value: str, *args: str) -> None:
        del ctx, value, args

    with pytest.raises(ValueError, match=re.escape(f"names [{unknown!r}]")):
        build_input_schema(fn, summary_template=template)


class _Colour(enum.Enum):
    RED = "red"
    DARK_BLUE = "blue"
    CRIMSON = "red"


class _Size(enum.IntEnum):
    SMALL = 1
    LARGE = 2


class _Status(models.TextChoices):
    OPEN = "open", "Open"
    IN_REVIEW = "in_review", "In review"


class _Priority(models.IntegerChoices):
    LOW = 1, "Low"
    HIGH = 2, "High"


class _Translated(models.TextChoices):
    DRAFT = "draft", gettext_lazy("Draft")


class _Opaque(enum.Enum):
    POINT = (1, object())


def _display(
    colour: _Colour,
    size: _Size,
    status: _Status,
    priority: _Priority,
    mode: Literal["fast", "slow"],
    day: datetime.date,
    at: datetime.datetime,
    secret: Annotated[str, Field(json_schema_extra={"x-hidden": True})],
    token: str = Field("", json_schema_extra={"x-hidden": True}),
) -> None:
    del colour, size, status, priority, mode, day, at, secret, token


def test_an_enum_a_literal_and_choices_are_one_of_const_and_title() -> None:
    props = build_input_schema(_display)["properties"]
    # An alias is not a member of its own, so it adds no second ``const``.
    assert props["colour"] == {
        "type": "string",
        "oneOf": [{"const": "red", "title": "RED"}, {"const": "blue", "title": "DARK_BLUE"}],
    }
    assert props["size"] == {
        "type": "integer",
        "oneOf": [{"const": 1, "title": "SMALL"}, {"const": 2, "title": "LARGE"}],
    }
    assert props["status"] == {
        "type": "string",
        "oneOf": [
            {"const": "open", "title": "Open"},
            {"const": "in_review", "title": "In review"},
        ],
    }
    assert props["priority"] == {
        "type": "integer",
        "oneOf": [{"const": 1, "title": "Low"}, {"const": 2, "title": "High"}],
    }
    assert props["mode"] == {
        "type": "string",
        "oneOf": [{"const": "fast", "title": "fast"}, {"const": "slow", "title": "slow"}],
    }


def test_a_date_and_a_datetime_are_strings_with_a_format() -> None:
    props = build_input_schema(_display)["properties"]
    assert props["day"] == {"type": "string", "format": "date"}
    assert props["at"] == {"type": "string", "format": "date-time"}


def test_x_hidden_comes_from_json_schema_extra_in_annotated_or_the_default() -> None:
    def fn(
        shown: Annotated[str, Field(json_schema_extra={"x-hidden": False, "other": 1})],
        dynamic: Annotated[str, Field(json_schema_extra=lambda schema: None)],
    ) -> None:
        del shown, dynamic

    props = build_input_schema(_display)["properties"]
    assert props["secret"] == {"type": "string", "x-hidden": True}
    assert props["token"] == {"type": "string", "x-hidden": True, "default": ""}
    assert build_input_schema(fn)["properties"] == {
        "shown": {"type": "string"},
        "dynamic": {"type": "string"},
    }


@pytest.mark.parametrize("value", ["yes", 1, "true", None], ids=repr)
def test_only_the_literal_true_stamps_x_hidden(value: Any) -> None:
    def fn(field: str = Field("", json_schema_extra={"x-hidden": value})) -> None:
        del field

    assert build_input_schema(fn)["properties"] == {"field": {"type": "string", "default": ""}}


def test_a_literal_mixes_types_and_enum_members() -> None:
    def fn(
        pick: Literal["a", 1, True, None],
        member: Literal[_Status.OPEN, _Priority.HIGH],
        optional: _Size | None = None,
    ) -> None:
        del pick, member, optional

    props = build_input_schema(fn)["properties"]
    assert props["pick"] == {
        "oneOf": [
            {"const": "a", "title": "a"},
            {"const": 1, "title": "1"},
            {"const": True, "title": "true"},
            {"const": None, "title": "null"},
        ]
    }
    assert props["member"] == {
        "oneOf": [{"const": "open", "title": "Open"}, {"const": 2, "title": "High"}]
    }
    assert props["optional"]["nullable"] is True
    assert props["optional"]["type"] == "integer"


def test_an_enum_whose_value_is_not_json_is_an_empty_fragment() -> None:
    def fn(point: _Opaque, odd: Literal["x", _Opaque.POINT], raw: Literal[b"y"]) -> None:
        del point, odd, raw

    props = build_input_schema(fn)["properties"]
    assert props["point"] == {}
    assert props["odd"] == {}
    # Bytes read as pydantic renders them in JSON mode.
    assert props["raw"] == {"type": "string", "oneOf": [{"const": "y", "title": "y"}]}


def test_a_lazy_choice_label_stays_lazy_until_the_catalog_resolves_it() -> None:
    def fn(state: _Translated) -> None:
        del state

    (option,) = build_input_schema(fn)["properties"]["state"]["oneOf"]
    assert isinstance(option["title"], Promise)
    with translation.override("en"):
        assert str(option["title"]) == "Draft"


_SAMPLES = [
    ({"colour": "red", "size": 1, "status": "open", "priority": 2, "mode": "fast"}, True),
    ({"colour": "blue", "size": 2, "status": "in_review", "priority": 1, "mode": "slow"}, True),
    ({"colour": "green", "size": 1, "status": "open", "priority": 2, "mode": "fast"}, False),
    ({"colour": "red", "size": 3, "status": "open", "priority": 2, "mode": "fast"}, False),
    ({"colour": "red", "size": 1, "status": "closed", "priority": 2, "mode": "fast"}, False),
    ({"colour": "red", "size": 1, "status": "open", "priority": 9, "mode": "fast"}, False),
    ({"colour": "red", "size": 1, "status": "open", "priority": 2, "mode": "medium"}, False),
    ({"colour": "RED", "size": "1", "status": "Open", "priority": "2", "mode": "fast"}, False),
]
_DATES = {"day": "2026-12-01", "at": "2026-12-01T10:00:00Z", "secret": "s", "flag": True}


def _labelled(
    colour: _Colour,
    size: _Size,
    status: _Status,
    priority: _Priority,
    mode: Literal["fast", "slow"],
    day: datetime.date,
    at: datetime.datetime,
    secret: Annotated[str, Field(json_schema_extra={"x-hidden": True})],
    flag: Literal[True, False],
) -> None:
    del colour, size, status, priority, mode, day, at, secret, flag


@pytest.mark.parametrize(("arguments", "valid"), _SAMPLES)
def test_the_schema_is_valid_json_schema_and_agrees_with_the_model_facing_one(
    arguments: dict[str, Any], valid: bool
) -> None:
    payload = {**arguments, **_DATES}
    hand_built = build_input_schema(_labelled)
    model_facing = Tool(_labelled).tool_def.parameters_json_schema
    verdicts = []
    for schema in (hand_built, model_facing):
        validator_class = jsonschema.validators.validator_for(schema)
        validator_class.check_schema(schema)
        validator = validator_class(schema, format_checker=validator_class.FORMAT_CHECKER)
        verdicts.append(validator.is_valid(payload))
    assert verdicts == [valid, valid]


def test_the_date_format_is_checked_by_a_format_checker() -> None:
    schema = build_input_schema(_labelled)
    checker = jsonschema.Draft202012Validator.FORMAT_CHECKER
    validator = jsonschema.Draft202012Validator(schema, format_checker=checker)
    assert not validator.is_valid({**_SAMPLES[0][0], **_DATES, "day": "1 December"})


class _Shape(enum.Enum):
    POINT = (0, 0)
    ORIGIN = (1, 1)


def test_values_of_no_json_scalar_type_carry_no_type() -> None:
    def fn(shape: _Shape, only: Literal[None]) -> None:
        del shape, only

    props = build_input_schema(fn)["properties"]
    assert props["shape"] == {
        "oneOf": [{"const": [0, 0], "title": "POINT"}, {"const": [1, 1], "title": "ORIGIN"}]
    }
    assert props["only"] == {"type": "null", "oneOf": [{"const": None, "title": "null"}]}
