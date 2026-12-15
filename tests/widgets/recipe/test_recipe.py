from __future__ import annotations

import copy
import json
from typing import Any

import jsonschema
import pytest

from django_spec_agents.widgets.recipe import (
    RecipeError,
    dump_recipe,
    parse_recipe,
    recipe_schema,
)
from django_spec_agents.widgets.recipe.utils import find_pointer, pointer_tokens

DOCUMENT: dict[str, Any] = {
    "format": "widget-recipe",
    "version": 1,
    "language": "jsonata-2",
    "timezone": "Europe/Budapest",
    "parameters": {"since": {"kind": "days_ago", "n": 7}, "today": {"kind": "today", "n": None}},
    "calls": [
        {
            "id": "rows",
            "tool": "list_rows",
            "toolset": "specs",
            "side": "server",
            "arguments": {"filter": {"since": "2026-12-01"}, "limit": 5},
            "argumentParameters": {"/filter/since": "since"},
        },
        {
            "id": "page",
            "tool": "read_page",
            "toolset": None,
            "side": "client",
            "arguments": {},
            "argumentParameters": {},
        },
    ],
    "paths": {"/rows": {"calls": ["rows"], "expr": "[calls.rows.items]"}},
    "frozen": ["/title"],
}


def _with(pointer: str, value: Any) -> dict[str, Any]:
    document = copy.deepcopy(DOCUMENT)
    *parents, last = pointer_tokens(pointer)
    container: Any = document
    for token in parents:
        container = container[int(token) if isinstance(container, list) else token]
    container[last] = value
    return document


def test_a_recipe_round_trips_through_its_stored_document() -> None:
    document = dump_recipe(parse_recipe(DOCUMENT))

    assert document == DOCUMENT
    assert json.loads(json.dumps(document)) == DOCUMENT


def test_the_schema_takes_what_parse_takes() -> None:
    schema = recipe_schema()
    validator = jsonschema.Draft202012Validator(schema)
    jsonschema.Draft202012Validator.check_schema(schema)

    assert validator.is_valid(DOCUMENT)
    assert schema["$defs"]["RecipeCall"]["required"] == ["id", "tool", "side"]
    assert not validator.is_valid(_with("/version", 2))
    assert not validator.is_valid(_with("/calls/0/argument_parameters", {}))


@pytest.mark.parametrize(
    ("pointer", "value"),
    [
        ("/format", "other"),
        ("/version", 2),
        ("/version", True),
        ("/version", "1"),
        ("/language", "jsonata-2/profile-1"),
    ],
)
def test_another_version_is_unsupported_rather_than_invalid(pointer: str, value: Any) -> None:
    with pytest.raises(RecipeError) as caught:
        parse_recipe(_with(pointer, value))

    assert caught.value.code == "unsupported"


def test_a_document_of_nothing_is_unsupported() -> None:
    with pytest.raises(RecipeError) as caught:
        parse_recipe({})

    assert caught.value.code == "unsupported"


@pytest.mark.parametrize(
    ("pointer", "value", "words"),
    [
        ("/extra", 1, "extra"),
        ("/timezone", "Mars/Olympus", "unknown timezone 'Mars/Olympus'"),
        ("/timezone", "", "unknown timezone"),
        ("/timezone", "../etc", "unknown timezone"),
        ("/parameters/since", {"kind": "days_ago"}, "n is required by days_ago"),
        ("/parameters/since", {"kind": "days_ago", "n": -1}, "greater than or equal to 0"),
        ("/parameters/since", {"kind": "days_ago", "n": 3661}, "less than or equal to 3660"),
        ("/parameters/today", {"kind": "today", "n": 1}, "n is required by days_ago"),
        ("/parameters/today", {"kind": "yesterday"}, "kind"),
        ("/parameters/2nd", {"kind": "today"}, "pattern"),
        ("/calls/1/id", "rows", "two calls share an id"),
        ("/calls/1/id", "a b", "pattern"),
        ("/calls/1/side", "worker", "side"),
        ("/calls/1/tool", "", "at least 1"),
        ("/calls/1/argumentParameters", {"/day": "other"}, "unknown parameter 'other'"),
        ("/calls/1/argumentParameters", {"/day": "today"}, "nothing is at '/day'"),
        ("/calls/0/argumentParameters", {"": "since"}, "names the whole document"),
        (
            "/calls/0/argumentParameters",
            {"/filter": "since", "/filter/since": "since"},
            "repeats or is inside",
        ),
        ("/calls", [DOCUMENT["calls"][1] | {"id": f"c{n}"} for n in range(51)], "at most 50"),
        ("/paths/~1rows/calls", ["rows", "gone"], "reads unknown calls ['gone']"),
        ("/paths/~1rows/expr", "", "at least 1"),
        ("/paths/~1rows/expr", "1" * 4097, "at most 4096"),
        ("/paths", {f"/p{n}": {"calls": [], "expr": "1"} for n in range(33)}, "at most 32"),
        ("/frozen", ["/rows"], "repeats or is inside"),
        ("/frozen", ["/rows/0"], "repeats or is inside"),
        ("/frozen", ["title"], "is not a JSON pointer"),
        ("/frozen", ["/"], "repeats or is inside"),
    ],
)
def test_an_invalid_recipe_says_what_is_wrong(pointer: str, value: Any, words: str) -> None:
    with pytest.raises(RecipeError) as caught:
        parse_recipe(_with(pointer, value))

    assert caught.value.code == "invalid"
    assert words in str(caught.value)


@pytest.mark.parametrize("count", [9, 12, 50])
def test_a_recipe_holds_fifty_calls_whatever_limit_a_host_compiles_under(count: int) -> None:
    document = _with("/calls", [DOCUMENT["calls"][0] | {"id": f"c{n}"} for n in range(count)])
    document["paths"] = {"/rows": {"calls": [f"c{count - 1}"], "expr": "calls"}}

    assert len(parse_recipe(document).calls) == count
    assert jsonschema.Draft202012Validator(recipe_schema()).is_valid(document)


def test_pointers_that_only_share_a_prefix_of_text_are_apart() -> None:
    parse_recipe(_with("/frozen", ["/rows2", "/row", "/a/rows"]))


def test_a_pointer_is_unescaped_and_reads_lists_by_index() -> None:
    document = {"a/b": [{"~1": "x"}]}

    container, key = find_pointer(document, "/a~1b/0/~01")
    assert container[key] == "x"
    for missing in ("/a~1b/1", "/a~1b/-", "/a~1b/00", "/a~1b/\u0660", "/a~1b/0/~1/0"):
        with pytest.raises(ValueError, match="nothing is at"):
            find_pointer(document, missing)
    for text_or_number in ("0", 5):
        with pytest.raises(ValueError, match="nothing is at"):
            find_pointer({"a": text_or_number}, "/a/0")
    with pytest.raises(ValueError, match="nothing is at"):
        find_pointer({"a": {"b": 1}}, "/a/0")
