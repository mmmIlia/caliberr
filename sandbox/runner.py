"""Runs ONLY inside the isolated image, never imported by the host application.

This is error reporting, not the security boundary. Code may bypass this runner;
Docker/VM resource, filesystem and network isolation must remain effective then.
"""

import __future__

import ast
import sys
import traceback


def execute(source: bytes, namespace: dict[str, object]) -> None:
    filename = "<model-python>"
    module = ast.parse(source.decode("utf-8", errors="strict"), filename)
    last = module.body[-1] if module.body else None
    if isinstance(last, ast.Expr):
        module.body.pop()
        statements = compile(module, filename, "exec")
        future_flags = 0
        for name in __future__.all_feature_names:
            future_flags |= getattr(__future__, name).compiler_flag
        expression = compile(
            ast.Expression(last.value), filename, "eval", flags=statements.co_flags & future_flags
        )
        exec(statements, namespace)
        value = eval(expression, namespace)
        if value is not None:
            print(repr(value))
    else:
        exec(compile(module, filename, "exec"), namespace)


if __name__ == "__main__":
    source = sys.stdin.buffer.read(32769)
    if len(source) > 32768:
        sys.exit(13)
    try:
        execute(source, {})
    except ModuleNotFoundError:
        traceback.print_exc(limit=2)
        sys.exit(11)
    except BaseException:
        traceback.print_exc(limit=2)
        sys.exit(12)
