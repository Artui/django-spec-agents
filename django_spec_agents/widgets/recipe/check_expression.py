from __future__ import annotations

from collections.abc import Collection

from jsonata import Jsonata
from jsonata.jexception import JException
from jsonata.regex_engine import CompiledPattern, RegexFlags

from django_spec_agents.widgets.recipe.profile_linter import ProfileLinter
from django_spec_agents.widgets.recipe.types.checked_expression import CheckedExpression
from django_spec_agents.widgets.recipe.types.profile_issue import ProfileIssue
from django_spec_agents.widgets.recipe.types.profile_rule import ProfileRule
from django_spec_agents.widgets.recipe.utils import alternatives_depth

_MAX_ALTERNATIVES = 3


class _RegexRefused(Exception):
    """Raised by the parser's regex hook, so a pattern is never compiled."""


def check_expression(expr: str, parameters: Collection[str]) -> CheckedExpression:
    """Parse ``expr`` and hold it to profile 1."""
    if alternatives_depth(expr) > _MAX_ALTERNATIVES:
        message = f"nests ?? or ?: over {_MAX_ALTERNATIVES} deep on the left; name the inner ones"
        return CheckedExpression([ProfileIssue(ProfileRule.COMPLEXITY, message, 0)])
    linter = ProfileLinter(parameters)
    try:
        jsonata = Jsonata(expr, _refuse_regex)
        issues = linter.lint(jsonata.ast)
    except _RegexRefused:
        message = "a regex runs differently in each runtime; compare or cut strings instead"
        return CheckedExpression([ProfileIssue(ProfileRule.REGEX, message, 0)])
    except RecursionError:
        return CheckedExpression([ProfileIssue(ProfileRule.COMPLEXITY, "nests too deep", 0)])
    except JException as error:
        issue = ProfileIssue(ProfileRule.SYNTAX, str(error), error.get_location())
        return CheckedExpression([issue])
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as error:
        return CheckedExpression([ProfileIssue(ProfileRule.SYNTAX, f"cannot parse: {error!r}", 0)])
    return CheckedExpression(issues, jsonata, linter.single_steps)


def _refuse_regex(pattern: str, flags: RegexFlags) -> CompiledPattern:
    raise _RegexRefused(pattern)
