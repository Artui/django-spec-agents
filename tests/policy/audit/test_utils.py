from __future__ import annotations

import datetime
import json
from decimal import Decimal
from enum import Enum, IntEnum
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django_service_specs import Impersonating

from django_spec_agents.policy.audit.utils import arguments_repr, impersonated_subject


class _Colour(IntEnum):
    RED = 1


class _Mood(str, Enum):
    CALM = "calm"


class _Unprintable:
    def __str__(self) -> str:
        raise RuntimeError("no text")


class _Open:
    def __init__(self, text: str) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text


_DAY = datetime.date(2025, 1, 2)


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"b": 1, "a": [1, 2.5, None, True], "c": {"z": "é", "y": float("nan")}},
        {"when": _DAY, "price": Decimal("1.50"), "tags": {"x"}, "pair": (1, "a")},
        {"colour": _Colour.RED, "mood": _Mood.CALM},
        {1: "a", 2: {"x": 1}, False: "b"},
    ],
)
def test_arguments_that_json_writes_keep_its_exact_text(arguments: dict[Any, Any]) -> None:
    assert arguments_repr(arguments) == json.dumps(arguments, default=str, sort_keys=True)


def test_string_keys_are_written_sorted_with_str_for_what_json_cannot() -> None:
    text = arguments_repr({"b": _DAY, "a": Decimal("1.5")})

    assert text == '{"a": "1.5", "b": "2025-01-02"}'


def test_date_keys_are_written_as_their_text_beside_their_values() -> None:
    text = arguments_repr({"m": {_DAY: "secret-token", datetime.date(2024, 12, 31): "other"}})

    assert text == '{"m": {"2024-12-31": "other", "2025-01-02": "secret-token"}}'


def test_keys_of_mixed_types_are_written_as_json_would_write_each() -> None:
    mixed = {"b": 1, 2: "two", None: "none", True: "yes", 1.5: "float", _DAY: "day"}

    text = arguments_repr(mixed)

    assert json.loads(text) == {
        "b": 1,
        "2": "two",
        "null": "none",
        "true": "yes",
        "1.5": "float",
        "2025-01-02": "day",
    }
    assert text == json.dumps(json.loads(text), sort_keys=True)


def test_keys_that_write_alike_are_all_kept() -> None:
    text = arguments_repr({1: "int", "1": "str", _Open("1"): "object"})

    assert json.loads(text) == {"1": "int", "1#2": "str", "1#3": "object"}


def test_a_key_whose_text_raises_is_a_marker_and_its_value_stays() -> None:
    text = arguments_repr({_Unprintable(): "kept", "ok": 1})

    assert json.loads(text) == {"<unprintable>": "kept", "ok": 1}


def test_a_value_whose_text_raises_is_a_marker_beside_the_rest() -> None:
    text = arguments_repr({"a": _Unprintable(), "b": "kept"})

    assert json.loads(text) == {"a": "<unprintable>", "b": "kept"}


def test_a_container_that_holds_itself_is_a_marker_where_it_returns() -> None:
    loop: dict[str, Any] = {"name": "loop"}
    loop["self"] = loop
    chain: list[Any] = []
    chain.append(chain)

    assert json.loads(arguments_repr(loop)) == {"name": "loop", "self": "<circular>"}
    assert json.loads(arguments_repr({"chain": chain})) == {"chain": ["<circular>"]}


def test_values_beside_keys_json_cannot_write_are_still_written_as_json_would() -> None:
    arguments = {_DAY: Decimal("1.5"), datetime.date(2024, 1, 1): [(_DAY, {"k": _Open("o")})]}

    text = arguments_repr({"m": arguments})

    assert json.loads(text) == {
        "m": {"2025-01-02": "1.5", "2024-01-01": [["2025-01-02", {"k": "o"}]]}
    }


def test_a_container_met_twice_without_a_loop_is_written_both_times() -> None:
    shared = {_DAY: 1}

    text = arguments_repr({"a": shared, "b": shared})

    assert json.loads(text) == {"a": {"2025-01-02": 1}, "b": {"2025-01-02": 1}}


def test_a_value_nested_past_the_limit_is_a_marker() -> None:
    deep: Any = {_DAY: "bottom"}
    for _ in range(100):
        deep = [deep]

    walked: Any = json.loads(arguments_repr({"deep": deep}))["deep"]
    levels = 0
    while isinstance(walked, list):
        [walked] = walked
        levels += 1

    assert (walked, levels) == ("<too deep>", 63)


def test_a_value_nested_past_what_json_can_write_still_gives_json_text() -> None:
    deep: Any = "bottom"
    for _ in range(100_000):
        deep = [deep]

    assert json.loads(arguments_repr({"deep": deep}))["deep"]


def test_a_nest_within_the_limit_holding_keys_json_cannot_write_is_still_written() -> None:
    deep: Any = {_DAY: "bottom"}
    for _ in range(60):
        deep = {"in": deep}

    text = arguments_repr(deep)

    assert "bottom" in text and "<too deep>" not in text


def test_an_argument_set_that_is_not_a_dict_is_still_text() -> None:
    assert arguments_repr(_Open("plain")) == '"plain"'
    assert arguments_repr(_Unprintable()) == json.dumps("<unprintable>")


def test_a_whole_number_python_will_not_write_is_a_marker() -> None:
    assert json.loads(arguments_repr({"n": 10**5000, "m": 1})) == {"n": "<unprintable>", "m": 1}


def test_values_past_the_limit_are_markers_so_shared_ones_cannot_multiply() -> None:
    shared: Any = [1]
    for _ in range(25):
        shared = [shared, shared]

    text = arguments_repr({_DAY: shared})

    assert "<too many>" in text
    assert len(text) < 2_000_000


def test_every_value_up_to_the_limit_is_written() -> None:
    # The dict and the list count as values too.
    within = json.loads(arguments_repr({_DAY: [1] * 99_998}))
    past = json.loads(arguments_repr({_DAY: [1] * 99_999}))

    assert "<too many>" not in within["2025-01-02"]
    assert past["2025-01-02"][-2:] == [1, "<too many>"]


@pytest.mark.parametrize(
    "principal",
    [
        None,
        "bot",
        SimpleNamespace(subject="sub-7"),
        SimpleNamespace(actor="client-7"),
        SimpleNamespace(actor=None, subject="sub-7"),
    ],
    ids=["none", "text", "only-a-subject", "only-an-actor", "a-subject-and-no-actor"],
)
def test_a_hosts_own_principal_is_no_impersonation(principal: Any) -> None:
    assert impersonated_subject(SimpleNamespace(principal=principal)) is None


def test_deps_with_no_principal_field_name_no_subject() -> None:
    assert impersonated_subject(object()) is None


class _Unreadable:
    @property
    def pk(self) -> Any:
        raise RuntimeError("no key")


@pytest.mark.parametrize(
    ("subject", "identifier"),
    [
        (get_user_model()(pk=7, username="ana"), "7"),
        (AnonymousUser(), "AnonymousUser"),
        ("ana", "ana"),
        (_Unreadable(), "<unprintable>"),
    ],
    ids=["a-user", "a-user-with-no-key", "text", "one-that-raises"],
)
def test_a_subject_is_named_whatever_it_is(subject: Any, identifier: str) -> None:
    deps = SimpleNamespace(principal=Impersonating("staff", subject))

    assert impersonated_subject(deps) == ("user", identifier)
