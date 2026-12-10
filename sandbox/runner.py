"""Runs ONLY inside the isolated image, never imported by the host application.

This is error reporting, not the security boundary. Code may bypass this runner;
Docker/VM resource, filesystem and network isolation must remain effective then.
"""

import sys
import traceback

source = sys.stdin.buffer.read(32769)
if len(source) > 32768:
    sys.exit(13)
try:
    exec(compile(source.decode("utf-8", errors="strict"), "<model-python>", "exec"), {})
except ModuleNotFoundError:
    traceback.print_exc(limit=2)
    sys.exit(11)
except BaseException:
    traceback.print_exc(limit=2)
    sys.exit(12)
