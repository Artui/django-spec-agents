from __future__ import annotations

from collections.abc import Callable

from django_spec_agents.policy.failure.describe_failure import describe_failure
from tests.connectors.raise_quoting_a_key import DESCRIBED, raise_quoting_a_key


def _caught(fail: Callable[[], object]) -> BaseException:
    try:
        fail()
    except BaseException as error:
        return error
    raise AssertionError("nothing was raised")


def _names(error: BaseException) -> str:
    return describe_failure(error).partition(" (raised at ")[0]


def test_it_names_the_chain_and_the_file_and_line_the_error_was_raised_at() -> None:
    assert describe_failure(_caught(raise_quoting_a_key)) == DESCRIBED


def test_the_error_being_handled_when_it_was_raised_is_named() -> None:
    def fail() -> None:
        try:
            raise KeyError("first")
        except KeyError:
            raise OSError("second")  # noqa: B904

    assert _names(_caught(fail)) == "OSError, KeyError"


def test_a_context_the_code_suppressed_is_left_out() -> None:
    def fail() -> None:
        try:
            raise KeyError("first")
        except KeyError:
            raise OSError("second") from None

    assert _names(_caught(fail)) == "OSError"


def test_the_cause_is_named_in_place_of_the_context_it_replaced() -> None:
    def fail() -> None:
        try:
            raise KeyError("first")
        except KeyError:
            raise OSError("second") from ValueError("cause")

    assert _names(_caught(fail)) == "OSError, ValueError"


def test_the_members_of_a_group_are_named_with_what_is_behind_each() -> None:
    member = ValueError("member")
    member.__cause__ = KeyError("cause")

    def fail() -> None:
        raise ExceptionGroup("outer", [ExceptionGroup("inner", [member]), OSError("other")])

    assert _names(_caught(fail)) == "ExceptionGroup, OSError, ValueError, KeyError"


def test_a_chain_that_comes_round_on_itself_ends() -> None:
    first, second = KeyError("first"), OSError("second")
    first.__context__, second.__context__ = second, first

    def fail() -> None:
        raise first

    assert _names(_caught(fail)) == "KeyError, OSError"
