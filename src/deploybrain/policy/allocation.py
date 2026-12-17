"""The pilot's only approved edit family and diagnostic."""

import ast
import re
import tokenize
from dataclasses import dataclass

from deploybrain.agent.ports import Scope
from deploybrain.contracts import InvestigationInput

from .changes import parse_python, tokens


@dataclass(frozen=True)
class AllocationPolicy:
    """Configured by the worker independently of the incident and model."""

    repository_id: str
    repo: str
    version = "allocation-v1"
    path = "src/dispatch/allocation.py"

    def applies_to(self, scope: Scope) -> bool:
        return (
            scope.attempt.repository_id == self.repository_id
            and scope.repo == self.repo and scope.allowed_path == self.path
        )

    def supports(self, data: InvestigationInput) -> bool:
        return data.route.category == "test_failure" and bool(re.fullmatch(
            r"tests/test_allocation\.py:[1-9][0-9]*: AssertionError: "
            r"can_allocate\(12, 12\) returned False\n?", data.log.text,
        ))

    def approves(self, original: str, proposal: str, parent: str, after: ast.Module) -> bool:
        if proposal != parent:
            return False
        before = parse_python(original)
        comparison = _boundary(before)
        if comparison is None or not isinstance(comparison.ops[0], ast.Lt):
            return False
        # Exactly one AST operator changes, and the bytes outside that token
        # must be identical, including comments, trivia and string literals.
        comparison.ops[0] = ast.LtE()
        if ast.dump(before) != ast.dump(after):
            return False
        if len(proposal) != len(original) + 1:
            return False
        offset = next(i for i, (a, b) in enumerate(zip(original, proposal)) if a != b)
        if proposal != original[:offset] + "=" + original[offset:]:
            return False
        prefix = original[:offset]
        position = (prefix.count("\n") + 1, len(prefix.rsplit("\n", 1)[-1]))
        return any(
            t.type == tokenize.OP and t.string == "<" and t.end == position
            for t in tokens(original)
        )


def _boundary(module: ast.Module) -> ast.Compare | None:
    functions = [
        node for node in module.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "can_allocate"
    ]
    if len(functions) != 1:
        return None
    function = functions[0]
    args = function.args
    if (
        not isinstance(function, ast.FunctionDef) or function.decorator_list
        or args.posonlyargs or args.vararg or args.kwarg or args.kwonlyargs or args.defaults
        or [arg.arg for arg in args.args] != ["requested", "available"]
    ):
        return None
    match function.body[-1]:
        case ast.Return(value=ast.Compare(
            left=ast.Name(id="requested"), ops=[_], comparators=[ast.Name(id="available")]
        ) as comparison):
            return comparison
    return None
