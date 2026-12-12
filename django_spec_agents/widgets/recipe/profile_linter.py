from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from typing import Any

from jsonata import Jsonata, Parser

from django_spec_agents.widgets.recipe.types.profile_functions import PROFILE_FUNCTIONS
from django_spec_agents.widgets.recipe.types.profile_issue import ProfileIssue
from django_spec_agents.widgets.recipe.types.profile_rule import ProfileRule

# The parser's own tree, whose fields each construct fills differently.
Node = Any
Guards = frozenset[int]

_MAX_VISITS = 10_000
_CONSTRUCTS = frozenset(
    [
        "path",
        "name",
        "binary",
        "unary",
        "string",
        "number",
        "value",
        "condition",
        "block",
        "bind",
        "function",
        "variable",
        "lambda",
        "sort",
        "filter",
        "index",
    ]
)
# Names a frame holds that an expression must not rebind, beside every built-in.
_RESERVED = frozenset({"", "$", "params"})
# These answer a lone match bare, or nothing at all for no match.
_LISTS = frozenset(
    [
        "append",
        "distinct",
        "each",
        "filter",
        "keys",
        "lookup",
        "map",
        "reverse",
        "sort",
        "spread",
        "zip",
    ]
)
_NOTHING_FOR_EMPTY = frozenset({"average", "max", "min", "reduce"})
# These answer nothing when handed nothing.
_PASS_NOTHING_ON = frozenset(
    [
        "abs",
        "ceil",
        "floor",
        "fromMillis",
        "length",
        "lowercase",
        "number",
        "power",
        "round",
        "sqrt",
        "string",
        "substring",
        "substringAfter",
        "substringBefore",
        "toMillis",
        "trim",
        "uppercase",
    ]
)
_READS_TEXT = frozenset(
    [
        "join",
        "length",
        "lowercase",
        "number",
        "string",
        "substring",
        "substringAfter",
        "substringBefore",
        "toMillis",
        "trim",
        "uppercase",
    ]
)
_ARITHMETIC = frozenset(["+", "-", "*", "/", "%", "<", ">", "<=", ">="])
# A field width in a date picture pads to that many characters.
_WIDE_PICTURE = re.compile(r",[^\]]*\d{3}")


class ProfileLinter:
    """Holds one expression's tree to profile 1; use `lint_expression`."""

    def __init__(self, parameters: Collection[str]) -> None:
        self._parameters = frozenset(parameters)
        self._issues: dict[tuple[ProfileRule, int], ProfileIssue] = {}
        self._bindings: dict[str, list[Node]] = {}
        self._locals: set[str] = set()
        self._keys: dict[int, int] = {}
        self._shapes: dict[tuple[Any, ...], int] = {}
        self._conditions: dict[int, Guards] = {}
        self._visits = 0
        self._read: set[int] = set()
        # The steps whose list would be mapped over in a place that needs a single value.
        self.single_steps: set[int] = set()

    def lint(self, tree: Node) -> list[ProfileIssue]:
        nodes = list(_nodes(tree))
        for node in nodes:
            self._collect_names(node)
        for node in nodes:
            self._check_node(node)
        # The second pass reads the tree by construct, so it runs on known constructs alone.
        if not self._issues:
            self._walk(tree, frozenset())
            self._check_result(tree, frozenset())
        return sorted(self._issues.values(), key=lambda issue: issue.position)

    def _refuse(self, rule: ProfileRule, message: str, node: Node) -> None:
        position = getattr(node, "position", None) or 0
        self._issues.setdefault((rule, position), ProfileIssue(rule, message, position))

    def _collect_names(self, node: Node) -> None:
        names = [node.focus, node.index]
        if node.type == "bind":
            names.append(node.lhs.value)
            self._bindings.setdefault(node.lhs.value, []).append(node.rhs)
        elif node.type == "lambda":
            names.extend(argument.value for argument in node.arguments)
        for name in filter(None, names):
            # The evaluator's hooks live in the same frame, under names that start with __.
            if name in _RESERVED or name in _built_ins() or name.startswith("__"):
                self._refuse(ProfileRule.NAME, f"${name} is taken; bind another name", node)
            self._locals.add(name)

    def _check_node(self, node: Node) -> None:
        # A group and a sort term are typeless holders of the nodes inside them.
        if node.type is not None and node.type not in _CONSTRUCTS:
            message = f"{node.type} ({node.value}) is outside the profile"
            self._refuse(ProfileRule.CONSTRUCT, message, node)
        elif node.type == "function":
            self._check_call(node)
        elif node.type == "path":
            self._check_path(node)
        elif node.type == "variable" and node.value == "params" and id(node) not in self._read:
            self._refuse_parameter(node)

    def _refuse_parameter(self, node: Node) -> None:
        message = "$params is read as $params.<name>, for a parameter of the recipe"
        self._refuse(ProfileRule.PARAMETER, message, node)

    def _check_call(self, node: Node) -> None:
        procedure = node.procedure
        if procedure.type not in ("variable", "lambda"):
            message = "only a named or an inline function may be called"
            self._refuse(ProfileRule.CONSTRUCT, message, node)
            return
        name = self._built_in(node)
        if name is None:
            return
        arguments = node.arguments
        if name not in PROFILE_FUNCTIONS:
            self._refuse(ProfileRule.FUNCTION, f"${name} is outside the profile", node)
        elif name == "sum" and not (arguments and _is_array(arguments[0])):
            message = "$sum of nothing is nothing, not 0; write $sum([ ... ])"
            self._refuse(ProfileRule.EMPTY, message, node)
        elif name == "join" and any(item.type != "string" for item in arguments[1:]):
            self._refuse(ProfileRule.LITERAL, "$join takes a literal separator", node)
        elif name in ("fromMillis", "toMillis") and any(
            item.type != "string" or _WIDE_PICTURE.search(item.value) for item in arguments[1:]
        ):
            message = f"${name} takes a literal picture, with no width above 99"
            self._refuse(ProfileRule.LITERAL, message, node)
        if name in _READS_TEXT and any(_whole_result(item.steps) for item in _paths(arguments)):
            self._refuse_prose(node)

    def _refuse_prose(self, node: Node) -> None:
        message = "a whole result is prose, and its wording changes; leave the path frozen"
        self._refuse(ProfileRule.PROSE, message, node)

    def _check_path(self, node: Node) -> None:
        first, *rest = node.steps
        if first.type == "variable" and first.value == "params":
            # A path is met before its steps, so this marks the variable as read by name.
            self._read.add(id(first))
            if not rest or rest[0].type != "name" or rest[0].value not in self._parameters:
                self._refuse_parameter(node)
        last = node.steps[-1]
        reads_text = last.type == "function" and self._built_in(last) in _READS_TEXT
        if reads_text and _whole_result(node.steps[:-1]):
            self._refuse_prose(last)

    def _built_in(self, node: Node) -> str | None:
        """The built-in a call names; `None` for a function of the expression's own."""
        procedure = node.procedure
        if procedure.type != "variable" or procedure.value in self._locals:
            return None
        return procedure.value

    # The second pass: what an expression answers on the days its data is thin.

    def _walk(self, node: Node, guards: Guards) -> None:
        self._visits += 1
        if self._visits > _MAX_VISITS:
            self._refuse(ProfileRule.COMPLEXITY, "nests too many alternatives", node)
            return
        if node.type == "variable":
            self._check_variable(node)
        if node.type == "condition":
            inside = guards | self._tested(node.condition)
            self._walk(node.condition, guards)
            for branch in filter(None, (node.then, node._else)):
                self._walk(branch, inside)
            return
        if node.type == "binary" and node.value in ("/", "%"):
            self._check_divisor(node.rhs, guards)
        if node.type == "bind" and node.rhs.type == "lambda":
            self._check_result(node.rhs.body, guards)
        for _, value in _pairs(node) if node.type == "unary" else ():
            self._check_result(value, guards)
        for _, value in _pairs(node.group) if node.group else ():
            self._check_result(value, guards, grouped=True)
        for child in _children(node):
            # A callee is a name, not a value.
            if child is not node.procedure or child.type == "lambda":
                self._walk(child, guards)

    def _check_variable(self, node: Node) -> None:
        if node.value in _RESERVED or node.value in self._locals:
            return
        if node.value in _built_ins():
            message = f"call ${node.value} where it is used; it is not passed as a value"
            self._refuse(ProfileRule.FUNCTION, message, node)
        else:
            self._refuse(ProfileRule.NAME, f"${node.value} is not bound", node)

    def _check_divisor(self, divisor: Node, guards: Guards) -> None:
        if divisor.type == "number" and divisor.value != 0:
            return
        if self._key(divisor) not in guards:
            message = "a divisor may be 0; test it first: $n = 0 ? null : $total / $n"
            self._refuse(ProfileRule.DIVISION, message, divisor)

    def _check_result(self, node: Node, guards: Guards, grouped: bool = False) -> None:
        for leaf, known in self._leaves(node, guards, frozenset()):
            if self._is_list(leaf, grouped):
                message = "one match would answer bare and none nothing; write [ ... ]"
                self._refuse(ProfileRule.SINGLETON, message, leaf)
            elif not grouped and self._is_nothing(leaf, known):
                message = "answers nothing when its data is empty; write ( ... ) ?? null"
                self._refuse(ProfileRule.EMPTY, message, leaf)
            elif leaf.type == "path" and not leaf.group:
                steps = leaf.steps[:-1]
                # A sort cut to one row settles every list before it.
                while any(step.type == "sort" for step in steps):
                    steps = steps[1:]
                self.single_steps.update(id(step) for step in steps if not _stages(step))

    def _leaves(
        self, node: Node, guards: Guards, seen: frozenset[str]
    ) -> Iterator[tuple[Node, Guards]]:
        """What ``node`` may answer with: through branches, blocks and the names it reads."""
        self._visits += 1
        if self._visits > _MAX_VISITS:
            self._refuse(ProfileRule.COMPLEXITY, "nests too many alternatives", node)
        elif node.group or _stages(node):
            yield node, guards
        elif node.type == "condition":
            inside = guards | self._tested(node.condition)
            for branch in filter(None, (node.then, node._else)):
                yield from self._leaves(branch, inside, seen)
            if node._else is None:
                yield node, guards
        elif node.type == "block" and node.expressions:
            yield from self._leaves(node.expressions[-1], guards, seen)
        elif node.type == "lambda" and node.thunk:
            yield from self._leaves(node.body, guards, seen)
        elif node.type == "variable" and node.value in self._bindings and node.value not in seen:
            if self._key(node) in guards:
                return
            for bound in self._bindings[node.value]:
                if bound.type != "lambda":
                    yield from self._leaves(bound, guards, seen | {node.value})
        else:
            yield node, guards

    def _is_list(self, node: Node, grouped: bool) -> bool:
        if node.group:
            return False
        steps = _steps(node)
        # A group's value sees all of the group's rows, unless it starts elsewhere.
        first = steps[0]
        picks = first.type == "variable" and (first.value or _stages(first))
        many = grouped and first.type in ("name", "variable") and not picks
        picked = False
        for index, step in enumerate(steps):
            before = many
            mapped = index and not picked and _is_built(step)
            if mapped or step.type == "sort" or step.focus or step.index or self._lists(step):
                many = True
            for stage in _stages(step):
                one = stage.type == "filter" and stage.expr.type == "number"
                many = (before and step.type != "sort") if one else True
                picked = picked or one
        return many

    def _lists(self, node: Node) -> bool:
        return node.type == "function" and self._built_in(node) in _LISTS

    def _is_nothing(self, node: Node, guards: Guards) -> bool:
        if self._key(node) in guards:
            return False
        # A group of no rows is an empty object.
        if node.group:
            return False
        if any(_stages(step) for step in _steps(node)):
            return True
        if node.type == "condition":
            return node._else is None
        if node.type == "binary" and node.value in _ARITHMETIC:
            return self._may_be_nothing(node.lhs, guards) or self._may_be_nothing(node.rhs, guards)
        if node.type == "unary" and node.value == "-":
            return self._may_be_nothing(node.expression, guards)
        if node.type != "function":
            return False
        name, arguments = self._built_in(node), node.arguments
        if name in _NOTHING_FOR_EMPTY:
            return not any(self._key(item) in guards for item in arguments)
        return name in _PASS_NOTHING_ON and any(
            self._may_be_nothing(item, guards) for item in arguments
        )

    def _may_be_nothing(self, node: Node, guards: Guards) -> bool:
        return any(
            self._is_nothing(leaf, known) for leaf, known in self._leaves(node, guards, frozenset())
        )

    def _tested(self, condition: Node) -> Guards:
        """What a condition reads, which its branches may then rely on."""
        if id(condition) not in self._conditions:
            nodes = list(_nodes(condition))
            self._visits += len(nodes)
            self._conditions[id(condition)] = frozenset(map(self._key, nodes))
        return self._conditions[id(condition)]

    def _key(self, node: Node) -> int:
        """Equal for two subtrees written the same way, whatever their positions."""
        if id(node) not in self._keys:
            shape = (
                node.type,
                type(node.value).__name__,
                str(node.value),
                *(self._key(child) for child in _children(node)),
            )
            self._keys[id(node)] = self._shapes.setdefault(shape, len(self._shapes))
        return self._keys[id(node)]


def _built_ins() -> Collection[str]:
    frame: Any = Jsonata.static_frame
    return frame.bindings


def _children(node: Node) -> Iterator[Node]:
    """Every node a node holds, whatever the field, so none is hidden from the checks."""
    stack = [value for key, value in vars(node).items() if key != "_outer_instance"]
    while stack:
        value = stack.pop()
        if isinstance(value, Parser.Symbol):
            yield value
        elif isinstance(value, (list, tuple)):
            stack.extend(value)


def _nodes(tree: Node) -> Iterator[Node]:
    """Every node of a tree once; `a ?? b` is parsed to a tree that holds `a` twice."""
    seen: set[int] = set()
    stack = [tree]
    while stack:
        node = stack.pop()
        if id(node) not in seen:
            seen.add(id(node))
            yield node
            stack.extend(_children(node))


def _stages(step: Node) -> list[Node]:
    return [*(step.predicate or ()), *(step.stages or ())]


def _pairs(node: Node) -> list[Any]:
    return node.lhs_object or []


def _is_array(node: Node) -> bool:
    return node.type == "unary" and node.value == "["


def _is_built(node: Node) -> bool:
    return node.type == "unary" and node.value in ("{", "[")


def _steps(node: Node) -> list[Node]:
    """A path's steps; any other node may carry filters as a path of one step does."""
    return node.steps if node.type == "path" else [node]


def _paths(nodes: list[Node]) -> list[Node]:
    return [node for node in nodes if node.type == "path"]


def _whole_result(steps: list[Node]) -> bool:
    """Whether the steps read one call's result and nothing inside it."""
    names = steps[1:] if steps[0].type == "variable" and steps[0].value in ("", "$") else steps
    return (
        len(names) == 2
        and names[0].value == "calls"
        and all(step.type == "name" and not _stages(step) for step in names)
    )
