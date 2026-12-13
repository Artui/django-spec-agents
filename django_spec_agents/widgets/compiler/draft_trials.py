from __future__ import annotations

import asyncio
import datetime
import json
import time
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import islice
from typing import Any

from pydantic_ai import ModelRetry, RunContext

from django_spec_agents.widgets.compiler.assemble_recipe import assemble_recipe
from django_spec_agents.widgets.compiler.types.compile_status import CompileStatus
from django_spec_agents.widgets.compiler.types.evidence import Evidence
from django_spec_agents.widgets.compiler.types.recipe_draft import RecipeDraft
from django_spec_agents.widgets.compiler.utils import narrow_recipe, telling_leaves
from django_spec_agents.widgets.recipe.probe_shape import probe_shape
from django_spec_agents.widgets.recipe.recipe_evaluator import RecipeEvaluator
from django_spec_agents.widgets.recipe.same_value import same_value
from django_spec_agents.widgets.recipe.types.path_outcome import PathOutcome
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode
from django_spec_agents.widgets.recipe.utils import find_pointer

_DIFFERENCES = 5
_VALUE_CHARS = 120
_LINE_CHARS = 400
_MESSAGE_CHARS = 6_000


class DraftTrials:
    """Judges one compile's drafts, `allowed` at most, and keeps the best beyond the run.

    Each trial has a thread of its own, since a closing event loop waits for its shared ones."""

    def __init__(
        self,
        evaluator: RecipeEvaluator,
        evidence: Evidence,
        data: Any,
        *,
        blank: Recipe,
        deadline: float,
        allowed: int,
    ) -> None:
        self.best = blank
        self.status = CompileStatus.DRAFTS_SPENT
        self._evaluator = evaluator
        self._evidence = evidence
        self._data = data
        self._blank = blank
        self._deadline = deadline
        self._allowed = allowed
        self._at = evidence.rendered_at or datetime.datetime.now(datetime.UTC)
        self._tried_at_step = 0

    async def try_recipe(self, ctx: RunContext[None], draft: RecipeDraft) -> None:
        """Ends the run on a draft that passes whole or is the last, and asks for another else."""
        if ctx.run_step == self._tried_at_step:
            raise ModelRetry("Send one draft at a time. Only your first was tried.")
        self._tried_at_step = ctx.run_step
        recipe, faults = assemble_recipe(draft, self._blank, self._evidence, self._data)
        thread = ThreadPoolExecutor(1)
        try:
            judging = asyncio.get_running_loop().run_in_executor(thread, self._judge, recipe)
            proven, failures = await judging
        except RecipeError:
            self.status = CompileStatus.UNAVAILABLE
            return
        finally:
            thread.shutdown(wait=False)
        faults += failures
        if self._covered(proven) < self._covered(self.best):
            faults.append("An earlier draft proved more than this one.")
        else:
            self.best = proven
        if not faults:
            self.status = CompileStatus.COMPLETE
        elif ctx.usage.requests < self._allowed:
            raise ModelRetry(_message(faults, list(self.best.paths)))

    def _covered(self, recipe: Recipe) -> int:
        """How many of the data's values the recipe's paths fill."""
        return sum(_leaves(self._saved(pointer)) for pointer in recipe.paths)

    def _saved(self, pointer: str) -> Any:
        container, key = find_pointer(self._data, pointer)
        return container[key]

    def _judge(self, recipe: Recipe) -> tuple[Recipe, list[str]]:
        """The recipe with its proven paths alone, and the fault of each other; runs in a thread."""
        saved = {pointer: self._saved(pointer) for pointer in recipe.paths}
        results = {call.id: self._evidence.results[call.id] for call in recipe.calls}
        faults: dict[str, str] = {}
        for pointer, outcome in self._evaluate(recipe, results).items():
            if outcome.error is not None:
                faults[pointer] = f"{pointer}: no answer: {outcome.error}"
            elif lines := list(islice(_differences(saved[pointer], outcome.value), _DIFFERENCES)):
                faults[pointer] = f"{pointer}: " + "; ".join(lines)
        for pointer in self._copied(narrow_recipe(recipe, saved.keys() - faults), results, saved):
            faults[pointer] = f"{pointer}: it repeats the data whatever the calls answer."
        reproduced = narrow_recipe(recipe, saved.keys() - faults)
        issues = probe_shape(
            self._evaluator,
            reproduced,
            results,
            saved,
            at=self._at,
            deadline=self._deadline,
        )
        faults |= {pointer: f"{pointer}: {issue.message}" for pointer, issue in issues.items()}
        return narrow_recipe(reproduced, saved.keys() - faults), list(faults.values())

    def _evaluate(self, recipe: Recipe, results: Mapping[str, Any]) -> dict[str, PathOutcome]:
        """Each path's own outcome: one behind a path that ended the child runs again."""
        late = RecipeError(RecipeErrorCode.TIMEOUT, "there was no time left to try it")
        outcomes = dict.fromkeys(recipe.paths, PathOutcome(error=late))
        paths = recipe.paths
        while paths and time.monotonic() < self._deadline:
            found = self._evaluator.evaluate(replace(recipe, paths=paths), results, at=self._at)
            outcomes |= found
            codes = {pointer: o.error.code for pointer, o in found.items() if o.error is not None}
            if RecipeErrorCode.UNAVAILABLE in codes.values():
                raise RecipeError(RecipeErrorCode.UNAVAILABLE, "no child process could start")
            paths = {p: paths[p] for p, code in codes.items() if code is RecipeErrorCode.NOT_RUN}
        return outcomes

    def _copied(
        self, recipe: Recipe, results: Mapping[str, Any], saved: Mapping[str, Any]
    ) -> list[str]:
        """The paths that write the saved data out, so still answer it when every call is null."""
        suspects = []
        for pointer, path in recipe.paths.items():
            seen = set().union(*(telling_leaves(results[call]) for call in path.calls))
            for leaf in telling_leaves(saved[pointer]):
                written = str(leaf).removesuffix(".0") in path.expr
                if written and (leaf in seen or not isinstance(leaf, str)):
                    suspects.append(pointer)
        nothing = dict.fromkeys(results)
        outcomes = self._evaluate(narrow_recipe(recipe, suspects), nothing)
        return [
            pointer
            for pointer, outcome in outcomes.items()
            if same_value(outcome.value, saved[pointer])
        ]


def _leaves(value: Any) -> int:
    """How many values a JSON value holds, an empty list or object being one."""
    if isinstance(value, dict):
        value = list(value.values())
    return sum(map(_leaves, value)) if isinstance(value, list) and value else 1


def _differences(saved: Any, got: Any, where: str = "") -> Iterator[str]:
    """Where an answer is not the saved value, one line each, with pointers inside the path."""
    if same_value(saved, got):
        return
    if isinstance(saved, dict) and isinstance(got, dict):
        yield from (f"{where}/{key} is missing" for key in saved if key not in got)
        yield from (f"{where}/{key} is not in the data" for key in got if key not in saved)
        for key in (key for key in saved if key in got):
            yield from _differences(saved[key], got[key], f"{where}/{key}")
    elif isinstance(saved, list) and isinstance(got, list):
        if len(saved) != len(got):
            yield f"{where or 'it'} has {len(got)} items, not {len(saved)}"
        for index, (one, other) in enumerate(zip(saved, got, strict=False)):
            yield from _differences(one, other, f"{where}/{index}")
    else:
        yield f"{where or 'it'} is {_short(got)}, not {_short(saved)}"


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= _VALUE_CHARS else f"{text[:_VALUE_CHARS]}..."


def _message(faults: list[str], proven: list[str]) -> str:
    """What the model reads: each fault cut short, as many as fit, and what to send again."""
    lines, size = [], 0
    for fault in faults:
        size += len(fault[:_LINE_CHARS])
        if size > _MESSAGE_CHARS:
            lines.append(f"and {len(faults) - len(lines)} more")
            break
        lines.append(fault[:_LINE_CHARS])
    if proven:
        lines.append(f"Proven, so send them again unchanged: {', '.join(proven)}"[:_MESSAGE_CHARS])
    return "\n".join(["This draft is not right yet.", *lines, "Send the whole recipe again."])


__all__ = ["DraftTrials"]
