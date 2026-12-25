"""One disposable container's interpreter, with bounded framed calls on separate FDs."""

import os
import resource
import runpy
import struct
import sys
import tempfile
import traceback
from contextlib import redirect_stderr, redirect_stdout

# Calls share only the user namespace. Redirect even raw writes to fd 1/2
# and disconnect fd 0 from the control stream before executing submitted code.
read_frame = os.fdopen(os.dup(0), "rb").read
control = os.fdopen(os.dup(1), "wb")
with open(os.devnull, "r+b") as null:
    for fd in (0, 1, 2):
        os.dup2(null.fileno(), fd)
execute = runpy.run_path("/runner.py")["execute"]
limit = int(sys.argv[1])
resource.setrlimit(resource.RLIMIT_FSIZE, (limit + 1, limit + 1))
namespace: dict[str, object] = {}

while header := read_frame(4):
    if len(header) != 4:
        sys.exit(13)
    (size,) = struct.unpack("!I", header)
    if not 0 < size <= 32768 or len(source := read_frame(size)) != size:
        sys.exit(13)
    status = 0
    with (
        tempfile.TemporaryFile() as output,
        tempfile.TemporaryFile() as errors,
        open(os.devnull, "r+b") as null,
    ):
        os.dup2(output.fileno(), 1)
        os.dup2(errors.fileno(), 2)
        with (
            os.fdopen(1, "w", buffering=1, encoding="utf-8", closefd=False) as stdout,
            os.fdopen(2, "w", buffering=1, encoding="utf-8", closefd=False) as stderr,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            try:
                execute(source, namespace)
            except BaseException as exc:
                status = 11 if isinstance(exc, ModuleNotFoundError) else 12
                try:
                    traceback.print_exc(limit=2)
                except OSError:
                    pass  # The host still receives a bounded output-limit status.
            finally:
                try:
                    stdout.flush()
                    stderr.flush()
                except OSError:
                    status = 14
                os.dup2(null.fileno(), 1)
                os.dup2(null.fileno(), 2)
        output.seek(0)
        errors.seek(0)
        out = output.read(limit + 1)
        err = errors.read(limit + 1)
        if len(out) + len(err) > limit or status == 14:
            status = 14
            out, err = out[:limit], err[: max(0, limit - len(out))]
        control.write(struct.pack("!4sBII", b"CBR1", status, len(out), len(err)))
        control.write(out)
        control.write(err)
        control.flush()
    if status not in (0, 12):
        break
