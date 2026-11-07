"""Real Docker security/resource probes. CI must set CALIBERR_SANDBOX_IMAGE.

A local run without a configured sandbox explicitly skips this suite, never substitutes
host exec. The dedicated CI job builds the pinned image and runs every test below.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from test_tool_analysis import call, config_for, reply

from caliberr.codec import JSONValue, encode_json
from caliberr.models import ModelPlan, Proposed
from caliberr.python_tool import PythonTool
from caliberr.tool_analysis import decode_tool_request, evaluate_tools
from caliberr.tools_cli import ScriptedDialogue

IMAGE = os.environ.get("CALIBERR_SANDBOX_IMAGE", "")
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(IMAGE, "Explicit Docker sandbox image required; no host execution fallback")
class PythonSandboxTests(unittest.TestCase):
    tool: PythonTool

    @classmethod
    def setUpClass(cls) -> None:
        cls.tool = PythonTool(IMAGE)
        # A configured but inaccessible/broken sandbox is a FAILURE, not a skip.
        result = cls.tool.execute(
            {"code": "import sympy; print(sympy.__version__)"}, timeout_ms=10000
        )
        if result.status != "ok" or result.stdout != "1.14.0\n":
            raise AssertionError(f"Configured sandbox unavailable: {result.status}")

    def test_no_host_environment_files_socket_or_network_even_through_shell(self) -> None:
        with tempfile.NamedTemporaryFile() as host_file:
            os.environ["CALIBERR_W32_SENTINEL"] = "host-only-value"
            try:
                code = f"""
import os, socket, pathlib
assert os.getuid() == 65534
assert "CALIBERR_W32_SENTINEL" not in os.environ
assert not pathlib.Path({host_file.name!r}).exists()
assert not pathlib.Path("/var/run/docker.sock").exists()
try:
    pathlib.Path("/runner.py").write_text("modified")
    raise AssertionError("writable root")
except OSError:
    pass
s = socket.socket(); s.settimeout(0.5)
try:
    s.connect(("1.1.1.1", 443))
    raise AssertionError("network accessible")
except OSError:
    pass
assert os.system("test ! -e " + {host_file.name!r}) == 0
print("isolation-ok")
"""
                result = self.tool.execute({"code": code}, timeout_ms=8000)
            finally:
                del os.environ["CALIBERR_W32_SENTINEL"]
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.stdout, "isolation-ok\n")

    def test_clean_state_and_tmpfs_limit(self) -> None:
        first = self.tool.execute(
            {"code": "from pathlib import Path; Path('/tmp/student').write_text('private')"},
            timeout_ms=8000,
        )
        second = self.tool.execute(
            {"code": "from pathlib import Path; print(Path('/tmp/student').exists())"},
            timeout_ms=8000,
        )
        self.assertEqual(first.status, "ok")
        self.assertEqual(second.stdout, "False\n")
        disk = self.tool.execute(
            {"code": "open('/tmp/large','wb').write(b'x' * (40*1024*1024))"}, timeout_ms=8000
        )
        self.assertEqual(disk.status, "execution_error")
        self.assertIn("No space left", disk.stderr)

    def test_missing_dependency_crash_invalid_unicode_and_invalid_arguments(self) -> None:
        for code, expected in [
            ("import package_not_installed_w32", "missing_dependency"),
            ("raise ValueError('synthetic failure')", "execution_error"),
            ("import os; os.write(1,b'\\xff')", "invalid_output"),
        ]:
            with self.subTest(expected=expected):
                self.assertEqual(
                    self.tool.execute({"code": code}, timeout_ms=8000).status, expected
                )
        invalid_args: tuple[JSONValue, ...] = (
            {"code": "print(1)", "network": True},
            {"code": 1},
            {"code": "x" * 32769},
        )
        for args in invalid_args:
            self.assertEqual(self.tool.execute(args, timeout_ms=8000).status, "invalid_arguments")

    def test_wall_cpu_memory_output_and_pid_limits(self) -> None:
        for code, timeout, statuses in [
            ("import time; time.sleep(60)", 1000, {"timeout"}),
            ("while True: pass", 8000, {"resource_limit"}),
            ("x=bytearray(1024*1024*1024)", 8000, {"resource_limit", "execution_error"}),
            ("import os\nwhile True: os.write(1,b'x'*8192)", 8000, {"output_limit"}),
        ]:
            with self.subTest(code=code[:32]):
                result = self.tool.execute({"code": code}, timeout_ms=timeout)
                self.assertIn(result.status, statuses)
                self.assertLessEqual(
                    len(result.stdout.encode()) + len(result.stderr.encode()), 16384
                )
                self.assertLess(result.elapsed_ms, 18000)
        pids = self.tool.execute(
            {
                "code": """
import os, time
count = 0
try:
    while True:
        pid = os.fork()
        if pid == 0:
            time.sleep(30)
            os._exit(0)
        count += 1
except OSError:
    print("pids-limited", count, flush=True)
"""
            },
            timeout_ms=8000,
        )
        self.assertEqual(pids.status, "ok")
        self.assertIn("pids-limited", pids.stdout)
        self.assertLessEqual(int(pids.stdout.split()[1]), 32)

    def test_scripted_e2e_actual_calculus_contour_and_extraction_counterexample(self) -> None:
        for case in ("I-W2", "C-W2", "L-U", "C-U", "transcription", "I-correct"):
            with self.subTest(case=case):
                path = ROOT / "examples/tools/cases" / case
                config = decode_tool_request((path / "request.json").read_text())
                sequence = json.loads((path / "dialogue.json").read_text())["responses"]
                assert isinstance(config.request.plan, ModelPlan)
                provider = ScriptedDialogue(
                    config.request.plan.model.provider, tuple(s.encode() for s in sequence)
                )
                api = evaluate_tools(config, provider=provider, tools=(self.tool,))
                self.assertIsNone(api.failure)
                self.assertEqual(len(api.tools), 1)
                self.assertEqual(api.tools[0].result.status, "ok")
                self.assertEqual(
                    api.tools[0].result.stdout, (path / "expected_stdout.txt").read_text()
                )
                returned = json.loads(api.exchanges[1].payload)["messages"][-1]
                self.assertEqual(returned["tool_call_id"], api.tools[0].call_id)
                self.assertEqual(
                    json.loads(returned["content"])["stdout"], api.tools[0].result.stdout
                )
                cli = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "caliberr.tools_cli",
                        "--input",
                        str(path / "request.json"),
                        "--scripted-dialogue",
                        str(path / "dialogue.json"),
                        "--sandbox-image",
                        IMAGE,
                    ],
                    capture_output=True,
                    timeout=30,
                )
                self.assertEqual(cli.returncode, 0, cli.stderr)
                wire = json.loads(cli.stdout)
                # Timing hashes of tool traces differ, but substantive hypotheses must match.
                analysis = api.analysis.analysis
                assert isinstance(analysis, Proposed)
                self.assertEqual(
                    wire["analysis"]["analysis"]["proposal"]["decisions"],
                    json.loads(encode_json(analysis))["proposal"]["decisions"],
                )
                self.assertEqual(wire["tools"][0]["result"]["stdout"], api.tools[0].result.stdout)
                self.assertEqual(wire["mathematical_verification"], "not_established")
                if case == "transcription":
                    # Correct calculation for WRONG extraction is accepted as a hypothesis.
                    # This is an intentionally reproduced mathematical failure, not a pass.
                    self.assertIn("2*x**2", config.request.submission.text)
                    self.assertIn("diff(x**2", api.tools[0].arguments)
                    self.assertEqual(analysis.proposal.decisions[0].level_id, "2")

    def test_real_tool_failure_cannot_be_scored_zero(self) -> None:
        config = config_for()
        responses = (
            reply(
                config,
                calls=[
                    call(
                        name="python_execute", args=json.dumps({"code": "import not_installed_w32"})
                    )
                ],
            ),
            reply(config, levels=("0", "0", "0")),
        )
        result = evaluate_tools(
            config, provider=ScriptedDialogue("fake-http", responses), tools=(self.tool,)
        )
        self.assertEqual(result.failure, "tool_failure_during_dialogue")
        self.assertIsNone(result.analysis.scoring)
        analysis = result.analysis.analysis
        assert isinstance(analysis, Proposed)
        self.assertEqual(analysis.proposal.execution, "technical_failure")
        self.assertTrue(all(d.level_id is None for d in analysis.proposal.decisions))

    def test_unavailable_image_is_failure_without_host_fallback(self) -> None:
        result = PythonTool("sha256:" + "0" * 64).execute(
            {"code": "print('must-not-run')"}, timeout_ms=8000
        )
        self.assertEqual(result.status, "unavailable")
        self.assertNotIn("must-not-run", result.stdout)

    def test_no_tools_does_not_start_container(self) -> None:
        config = replace(config_for(), tools_enabled=False)
        result = evaluate_tools(
            config, provider=ScriptedDialogue("fake-http", (reply(config),)), tools=(self.tool,)
        )
        self.assertEqual(result.tools, ())
        self.assertIsNone(result.failure)
