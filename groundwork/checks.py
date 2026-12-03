"""Targeted, non-executing checks for repository data."""
import ast
import json
from pathlib import PurePosixPath


class Unsupported(Exception):
    pass


def literal(node):
    if isinstance(node, ast.Constant) and type(node.value) in (bool, int, str, type(None)):
        return node.value
    raise Unsupported


def expression(node, variables):
    if isinstance(node, ast.Name) and node.id in variables:
        return variables[node.id]
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left = expression(node.left, variables)
        right = expression(node.comparators[0], variables)
        if isinstance(node.ops[0], ast.Eq):
            return left == right
        if isinstance(node.ops[0], ast.NotEq):
            return left != right
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not expression(node.operand, variables)
    return literal(node)


def result_of(body, variables):
    for stmt in body:
        if isinstance(stmt, ast.Return) and stmt.value:
            return expression(stmt.value, variables)
        if isinstance(stmt, ast.If):
            branch = stmt.body if expression(stmt.test, variables) else stmt.orelse
            value = result_of(branch, variables)
            if value is not FALLTHROUGH:
                return value
        else:
            raise Unsupported
    return FALLTHROUGH


FALLTHROUGH = object()


def check_examples(trees):
    """Interpret a deliberately small subset of imported, pure Python functions and tests."""
    records = []
    for path, tree in trees.items():
        if not PurePosixPath(path).name.startswith("test_"):
            continue
        imports = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and stmt.module and not stmt.level:
                module = stmt.module.replace(".", "/") + ".py"
                if module in trees:
                    for name in stmt.names:
                        imports[name.asname or name.name] = (module, name.name)
        for test in tree.body:
            if not isinstance(test, ast.FunctionDef) or not test.name.startswith("test_"):
                continue
            if test.decorator_list or test.args.args or len(test.body) != 1:
                continue
            assertion = test.body[0]
            if not isinstance(assertion, ast.Assert):
                continue
            cmp = assertion.test
            if not isinstance(cmp, ast.Compare) or len(cmp.ops) != 1 or not isinstance(cmp.ops[0], ast.Eq):
                continue
            call = cmp.left
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.keywords:
                continue
            target = imports.get(call.func.id)
            if not target:
                continue
            module, name = target
            funcs = [f for f in trees[module].body if isinstance(f, ast.FunctionDef) and f.name == name]
            if len(funcs) != 1:
                continue
            func = funcs[0]
            args = func.args
            if func.decorator_list or args.defaults or args.kwonlyargs or args.vararg or args.kwarg:
                continue
            params = args.posonlyargs + args.args
            if len(params) != len(call.args):
                continue
            try:
                expected = literal(cmp.comparators[0])
                actual = result_of(func.body, {p.arg: literal(v) for p, v in zip(params, call.args)})
            except Unsupported:
                continue
            if actual is FALLTHROUGH:
                actual = None
            records.append(dict(check="isolated function-body example", file=path, line=assertion.lineno,
                                target=module, function=name, expected=expected, observed=actual,
                                passed=actual == expected))
    return records


def inspect(documents):
    records, trees = [], {}
    for path, source in documents.items():
        try:
            if path.endswith(".py"):
                compile(source, path, "exec", dont_inherit=True)
                trees[path] = ast.parse(source)
            elif path.endswith(".json"):
                json.loads(source)
            else:
                continue
            records.append(dict(check="syntax", file=path, passed=True))
        except (SyntaxError, json.JSONDecodeError, ValueError) as exc:
            records.append(dict(check="syntax", file=path, line=getattr(exc, "lineno", None),
                                passed=False, detail=str(exc)[:240]))
    return records + check_examples(trees)
