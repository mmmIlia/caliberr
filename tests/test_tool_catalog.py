"""Issue #38: file preflight, native tool loop, actual sandbox and audit."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import patch

from caliberr.codec import hash_json
from caliberr.direct import ChatCompletionsProvider, bytes_hash
from caliberr.file_batch import BatchIndex, BatchInputError, ProviderFactory, run_file_batch
from caliberr.python_tool import PythonTool
from caliberr.tools_cli import ScriptedDialogue

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/tool-catalog"
IMAGE = os.environ.get("CALIBERR_SANDBOX_IMAGE", "")
FAKE_IMAGE = "sha256:" + "0" * 64
NAME = "check_antiderivative"


def native(name: str, arguments: dict[str, Any]) -> bytes:
    return json.dumps(
        {
            "model": "controlled-1",
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "test-call",
                                "type": "function",
                                "function": {"name": name, "arguments": json.dumps(arguments)},
                            }
                        ],
                    },
                }
            ],
        }
    ).encode()


class CatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = self.root / "inputs"
        shutil.copytree(EXAMPLE, self.data)
        self.manifest = self.data / "manifest.json"
        self.catalog = self.data / "catalog/catalog.json"
        self.source = self.catalog.with_name("antiderivative.py")
        self.spec = self.read(self.manifest)
        self.catalog_spec = self.read(self.catalog)
        self.dialogues = {
            (row["task_id"], row["submission_id"]): tuple(r.encode() for r in row["responses"])
            for row in self.read(self.data / "controlled.json")["dialogues"]
        }

    @staticmethod
    def read(path: Path) -> dict[str, Any]:
        return json.loads(path.read_bytes())  # type: ignore[no-any-return]

    def save(self) -> None:
        self.manifest.write_text(json.dumps(self.spec), encoding="utf-8")
        self.catalog.write_text(json.dumps(self.catalog_spec), encoding="utf-8")

    def provider(self, task: str, work: str) -> ScriptedDialogue:
        return ScriptedDialogue("controlled", self.dialogues[task, work])

    def run_batch(
        self, name: str, *, factory: ProviderFactory | None = None, image: str = IMAGE or FAKE_IMAGE
    ) -> BatchIndex:
        return run_file_batch(
            self.manifest,
            self.root / name,
            provider_factory=factory or self.provider,
            sandbox_image=image,
            tool_catalog=self.catalog,
        )

    def test_preflight_validates_every_group_before_constructing_provider(self) -> None:
        original, original_catalog = deepcopy(self.spec), deepcopy(self.catalog_spec)

        def forbidden(*_: str) -> ScriptedDialogue:
            self.fail("Invalid preflight reached provider factory")

        for case in (
            "version",
            "duplicate",
            "reserved",
            "schema",
            "description",
            "traversal",
            "symlink",
            "catalog_symlink",
            "source_limit",
            "config_limit",
            "count",
            "payload",
            "trace",
            "budget",
            "legacy",
            "bad_python_version",
        ):
            with self.subTest(case=case):
                self.spec, self.catalog_spec = deepcopy(original), deepcopy(original_catalog)
                source = self.source.read_bytes()
                entry = self.catalog_spec["tools"][0]
                tools = self.spec["groups"][1]["tools"]
                catalog = self.catalog
                match case:
                    case "version":
                        tools[0]["version"] = "2"
                    case "duplicate":
                        self.catalog_spec["tools"].append(deepcopy(entry))
                    case "reserved":
                        entry["name"] = "python_execute"
                    case "schema":
                        entry["parameters"]["$ref"] = "elsewhere.json"
                    case "description":
                        entry["description"] = " "
                    case "traversal":
                        entry["source"] = "../outside.py"
                    case "symlink":
                        alias = self.source.with_name("alias.py")
                        alias.symlink_to(self.source)
                        entry["source"] = alias.name
                    case "catalog_symlink":
                        self.catalog = self.catalog.with_name("alias.json")
                        self.catalog.symlink_to(catalog)
                    case "source_limit":
                        self.source.write_bytes(b"#" * 12289)
                    case "config_limit":
                        tools[0]["config"] = "a" * 4097
                    case "count":
                        self.spec["groups"][1]["tools"] = tools * 3
                    case "payload":
                        self.spec["model"]["max_input_bytes"] = 1024
                    case "trace":
                        self.spec["tool_budget"]["trace_bytes"] = 1024
                    case "budget":
                        self.spec["limits"]["max_calls"] -= 1
                    case "legacy":
                        self.spec["schema_version"] = 1
                    case "bad_python_version":
                        tools[1]["version"] = "2"
                try:
                    if case == "catalog_symlink":
                        self.catalog = catalog
                        self.save()
                        self.catalog = catalog.with_name("alias.json")
                    else:
                        self.save()
                    with self.assertRaises(BatchInputError):
                        self.run_batch(case, factory=forbidden)
                    self.assertFalse((self.root / case).exists())
                finally:
                    self.catalog = catalog
                    self.source.write_bytes(source)

    def test_bad_arguments_and_unknown_tool_never_launch_code(self) -> None:
        # A controlled final is valid, but cannot undo a technical failure.
        cases: tuple[tuple[str, dict[str, Any], str | None], ...] = (
            (NAME, {"terms": True}, "invalid_arguments"),
            (NAME, {"terms": [], "config": {"initial": "99"}}, "invalid_arguments"),
            (NAME, {"terms": [], "extra": 1}, "invalid_arguments"),
            (NAME, {"terms": [{"p": True, "q": 0, "c": "1"}]}, "invalid_arguments"),
            (NAME, {"terms": "'); print('injected')"}, "invalid_arguments"),
            (NAME, {"terms": [{"p": 0, "q": 0, "c": "é" * 32}] * 64}, "invalid_arguments"),
            ("python_execute", {"code": "print(1)"}, None),
            ("unknown_tool", {}, None),
        )
        for n, (name, args, expected) in enumerate(cases):
            with self.subTest(name=name, args=str(args)[:100]):
                prefix = str(n)
                self.spec["groups"] = [self.spec["groups"][0]]
                self.spec["groups"][0]["solutions"] = ["b1/solutions/correct.txt"]
                self.save()
                key = ("prof-b1-1vi", "correct")
                self.dialogues[key] = (native(name, args), self.dialogues[key][-1])
                with patch.object(PythonTool, "execute", side_effect=AssertionError("ran tool")):
                    index = self.run_batch(prefix)
                row = index.results[0]
                self.assertEqual(row.status, "technical_failure")
                report = self.read(self.root / prefix / row.report)["result"]
                self.assertIsNone(report["analysis"]["scoring"])
                statuses = [event["result"]["status"] for event in report["tools"]]
                self.assertEqual(statuses, [] if expected is None else [expected])

    @unittest.skipUnless(IMAGE, "requires provisioned Docker sandbox")
    def test_real_math_and_python_with_wheel_api_cli_parity(self) -> None:
        api = self.run_batch("api")
        cli = subprocess.run(
            [
                str(Path(sys.executable).with_name("caliberr-files")),
                "--manifest",
                str(self.manifest),
                "--tool-catalog",
                str(self.catalog),
                "--controlled",
                str(self.data / "controlled.json"),
                "--sandbox-image",
                IMAGE,
                "--provider-id",
                "controlled",
                "--output-dir",
                str(self.root / "cli"),
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )
        self.assertEqual(json.loads(cli.stdout), self.read(self.root / "api/index.json"))
        audit = self.read(self.root / "api/tool-catalog.json")
        self.assertEqual(len(audit["tools"]), 1)
        source = audit["tools"][0]
        self.assertEqual(source["source"].encode(), self.source.read_bytes())
        self.assertEqual(source["source_hash"], bytes_hash(self.source.read_bytes()))
        self.assertEqual(source["version"], "1")
        self.assertEqual(
            source["metadata_hash"],
            hash_json(
                {
                    key: source[key]
                    for key in ("name", "version", "description", "parameters", "source_path")
                }
            ),
        )
        self.assertEqual(audit, self.read(self.root / "cli/tool-catalog.json"))
        profiles = []
        for n in (1, 2):
            relative = f"group-{n:02}/tool-profile.json"
            profile = self.read(self.root / "api" / relative)
            self.assertEqual(profile, self.read(self.root / "cli" / relative))
            self.assertEqual(
                profile["hash"], hash_json({k: v for k, v in profile.items() if k != "hash"})
            )
            self.assertEqual(profile["tools"][0]["source_hash"], source["source_hash"])
            self.assertEqual(profile["sandbox_image"], IMAGE)
            profiles.append(profile)
        self.assertNotEqual(profiles[0]["hash"], profiles[1]["hash"])
        self.assertNotEqual(api.results[0].context_hash, api.results[-1].context_hash)

        expected = (
            ("complete", "3.75", (True, True, "0")),
            ("complete", "1.25", (False, True, "0")),
            ("partial", None, None),
            ("complete", "3.75", (True, True, "1")),
            ("complete", "2.5", (True, False, "0")),
        )
        for row, (status, total, math) in zip(api.results, expected, strict=True):
            with self.subTest(work=row.submission_id):
                self.assertEqual(row.status, status)
                report = self.read(self.root / "api" / row.report)
                self.assertEqual(report["mathematical_verification"], "not_established")
                self.assertFalse(report["official_release"])
                self.assertEqual(
                    report["tool_profile_hash"],
                    profiles[0 if row.task_id == "prof-b1-1vi" else 1]["hash"],
                )
                result = report["result"]
                other = self.read(self.root / "cli" / row.report)["result"]
                self.assertEqual(result["analysis"], other["analysis"])
                self.assertEqual(result["analysis"]["scoring"]["total"], total)
                events = result["tools"]
                custom = events[0]
                self.assertEqual(custom["result"]["status"], "ok")
                self.assertEqual(custom["call_id"], f"{row.submission_id}-check")
                summary = json.loads(custom["result"]["stdout"])
                if math is None:
                    self.assertEqual(summary["status"], "unsupported")
                    self.assertNotIn("derivative_matches", summary)
                else:
                    self.assertEqual(summary["status"], "checked")
                    self.assertEqual(
                        (
                            summary["derivative_matches"],
                            summary["initial_matches"],
                            summary["value_at_1"],
                        ),
                        math,
                    )
                prefix = Path(row.report).parent
                first = self.read(self.root / "api" / prefix / "exchange-01.request.json")
                final = self.read(self.root / "api" / prefix / "exchange-02.request.json")
                self.assertEqual(first["tool_choice"], "auto")
                names = [entry["function"]["name"] for entry in first["tools"]]
                self.assertEqual(
                    names, [NAME] if row.task_id == "prof-b1-1vi" else [NAME, "python_execute"]
                )
                self.assertNotIn("integrand", json.dumps(first))
                self.assertEqual(
                    set(first["tools"][0]["function"]), {"name", "description", "parameters"}
                )
                followups = [message for message in final["messages"] if message["role"] == "tool"]
                self.assertEqual(
                    [msg["tool_call_id"] for msg in followups], [e["call_id"] for e in events]
                )
                for msg, event, cli_event in zip(followups, events, other["tools"], strict=True):
                    self.assertEqual(json.loads(msg["content"]), event["result"])
                    self.assertEqual(event["arguments"], cli_event["arguments"])
                    self.assertEqual(event["result"]["stdout"], cli_event["result"]["stdout"])
                if row.submission_id == "split-correct":
                    self.assertEqual(events[1]["result"]["stdout"], "1\n")

    @unittest.skipUnless(IMAGE, "requires provisioned Docker sandbox")
    def test_python_displays_the_final_expression_once(self) -> None:
        sandbox = PythonTool(IMAGE)
        for source, expected in (
            ('import sympy as s\nx = s.Symbol("x")\ns.expand((x + 1)**2)', "x**2 + 2*x + 1\n"),
            ("print(4)", "4\n"),
            ("items = []\n(items.append(1), len(items))[1]", "1\n"),
            ("None", ""),
            ("x = 2", ""),
        ):
            with self.subTest(source=source):
                result = sandbox.execute({"code": source}, timeout_ms=8000)
                self.assertEqual((result.status, result.stdout), ("ok", expected))

    @unittest.skipUnless(IMAGE, "requires provisioned Docker sandbox")
    def test_frozen_source_and_profile_changes_do_not_change_context_identity(self) -> None:
        self.spec["groups"] = [self.spec["groups"][0]]
        self.spec["groups"][0]["solutions"] = ["b1/solutions/correct.txt"]
        self.save()
        original = self.source.read_bytes()

        class MutatingDialogue(ScriptedDialogue):
            def complete(inner, payload: bytes, *, timeout_ms: int) -> bytes:
                self.source.write_text("def run(arguments, config): return {'changed': True}\n")
                return super().complete(payload, timeout_ms=timeout_ms)

        frozen = self.run_batch(
            "frozen",
            factory=lambda task, work: MutatingDialogue("controlled", self.dialogues[task, work]),
        )
        changed = self.run_batch("changed")
        self.source.write_bytes(original)
        self.catalog_spec["tools"][0]["description"] += " Exact arithmetic."
        self.save()
        described = self.run_batch("description")
        self.catalog_spec["tools"][0]["description"] = self.read(EXAMPLE / "catalog/catalog.json")[
            "tools"
        ][0]["description"]
        self.spec["groups"][0]["tools"][0]["config"]["initial"] = "2"
        self.save()
        configured = self.run_batch("config")
        runs = ("frozen", "changed", "description", "config")
        profiles = [
            self.read(self.root / run / "group-01/tool-profile.json")["hash"] for run in runs
        ]
        self.assertEqual(len(set(profiles)), 4)
        self.assertEqual(
            len({idx.results[0].context_hash for idx in (frozen, changed, described, configured)}),
            1,
        )
        outputs = [
            json.loads(
                self.read(self.root / run / idx.results[0].report)["result"]["tools"][0]["result"][
                    "stdout"
                ]
            )
            for run, idx in zip(runs, (frozen, changed, described, configured), strict=True)
        ]
        self.assertTrue(outputs[0]["derivative_matches"])
        self.assertEqual(outputs[1], {"changed": True})
        self.assertTrue(outputs[2]["initial_matches"])
        self.assertFalse(outputs[3]["initial_matches"])

    def test_credentials_in_config_metadata_and_source_are_rejected(self) -> None:
        key = "dummy-catalog-credential"
        unicode_key = "".join(f"\\u{ord(c):04x}" for c in key)

        class Offline(ChatCompletionsProvider):
            def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
                raise AssertionError("credential preflight reached transport")

        original = self.source.read_bytes()
        for case in ("config", "description", "source", "escaped_source"):
            with self.subTest(case=case):
                self.catalog_spec["tools"][0]["description"] = "Example"
                config = self.spec["groups"][1]["tools"][0]["config"]
                config.pop("private", None)
                self.source.write_bytes(original)
                match case:
                    case "config":
                        config["private"] = unicode_key
                    case "description":
                        self.catalog_spec["tools"][0]["description"] = key
                    case "source":
                        self.source.write_bytes(original + f"\n# {key}\n".encode())
                    case _:
                        self.source.write_bytes(original + f"\n# {unicode_key}\n".encode())
                self.save()
                with self.assertRaisesRegex(BatchInputError, "credential appears"):
                    self.run_batch(case, factory=lambda *_: Offline("controlled", "", key))
                self.assertEqual(list((self.root / case).iterdir()), [])

    @unittest.skipUnless(IMAGE, "requires provisioned Docker sandbox")
    def test_real_failures_are_local_and_an_unsupported_candidate_is_not_executed_as_code(
        self,
    ) -> None:
        self.spec["groups"] = [self.spec["groups"][0]]
        self.spec["groups"][0]["solutions"] = [
            "b1/solutions/correct.txt",
            "b1/solutions/wrong-derivative.txt",
        ]
        self.spec["tool_budget"]["tool_timeout_ms"] = 2000
        self.save()
        # The second work finishes without a tool so it is unaffected by any tool fault.
        first_key = ("prof-b1-1vi", "correct")
        other = ("prof-b1-1vi", "wrong-derivative")
        self.dialogues[other] = self.dialogues[other][-1:]
        original = self.source.read_text()
        final = self.dialogues[first_key][-1]
        cases = {
            "execution_error": "raise ValueError('bad tool')",
            "invalid_output": "print('not JSON'); return {}",
            "output_limit": "return 'x' * 40000",
            "timeout": "import time; time.sleep(20)",
        }
        for status, body in cases.items():
            with self.subTest(status=status):
                self.source.write_text(f"def run(arguments, config):\n    {body}\n")
                index = self.run_batch(status)
                row, next_row = index.results
                self.assertEqual(row.status, "technical_failure")
                self.assertEqual(next_row.status, "complete")
                result = self.read(self.root / status / row.report)["result"]
                self.assertEqual(result["tools"][0]["result"]["status"], status)
                self.assertIsNone(result["analysis"]["scoring"])
        self.source.write_text(original)
        self.dialogues[first_key] = (
            native(NAME, {"terms": [{"c": "');print('forged')#", "p": 0, "q": 0}]}),
            final,
        )
        index = self.run_batch("data")
        report = self.read(self.root / "data" / index.results[0].report)
        result = report["result"]["tools"][0]["result"]
        # The string passes the structural schema but never becomes executable source.
        self.assertEqual(result["status"], "ok")
        self.assertEqual(json.loads(result["stdout"])["status"], "unsupported")
        self.assertNotIn("forged", result["stdout"])

    @unittest.skipUnless(IMAGE, "requires provisioned Docker sandbox")
    def test_isolation_and_escaped_secrets_in_results_and_model_arguments(self) -> None:
        key = "dummy-output-credential"
        self.spec["groups"] = [self.spec["groups"][0]]
        self.spec["groups"][0]["solutions"] = ["b1/solutions/correct.txt"]
        self.save()
        # Split the synthetic probe so the actual credential is absent from input files.
        self.source.write_text(
            "def run(arguments, config):\n"
            "    import errno, os, socket\n"
            "    from pathlib import Path\n"
            "    disconnected = False\n"
            "    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe_socket:\n"
            "        try:\n"
            "            probe_socket.connect(('192.0.2.1', 9))\n"
            "        except OSError as exc:\n"
            "            disconnected = exc.errno == errno.ENETUNREACH\n"
            "    isolation = [os.getuid() != 0, 'CALIBERR_FAKE_HOST' not in os.environ, "
            f"not Path({str(self.source)!r}).exists(), "
            "disconnected]\n"
            "    probe = 'dummy-output-' + 'credential'\n"
            "    escaped = ''.join(chr(92) + 'u%04x' % ord(c) for c in probe)\n"
            "    return {'isolation': isolation, 'probe': escaped}\n"
        )
        dialogue = self.dialogues["prof-b1-1vi", "correct"]

        def offline(responses: tuple[bytes, ...]) -> ProviderFactory:
            class Offline(ChatCompletionsProvider):
                def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
                    return next(iterator)

            iterator = iter(responses)
            return lambda *_: Offline("controlled", "", key)

        with patch.dict(os.environ, {"CALIBERR_FAKE_HOST": "fake-secret-only-on-host"}):
            control = self.run_batch("isolation")
        result = self.read(self.root / "isolation" / control.results[0].report)["result"]
        stdout = json.loads(result["tools"][0]["result"]["stdout"])
        self.assertEqual(stdout["isolation"], [True] * 4)
        self.assertNotIn("fake-secret-only-on-host", result["tools"][0]["result"]["stdout"])
        guarded = self.run_batch("guarded_tool", factory=offline(dialogue))
        row = guarded.results[0]
        self.assertEqual(row.status, "technical_failure")
        result = self.read(self.root / "guarded_tool" / row.report)["result"]
        event = result["tools"][0]
        self.assertEqual(event["result"]["status"], "invalid_output")
        self.assertEqual(event["result"]["stdout"], "")
        self.assertIsNone(result["analysis"]["scoring"])

        unicode_key = "".join(f"\\u{ord(c):04x}" for c in key)
        escaped_call = native(NAME, {"terms": [{"p": 0, "q": 0, "c": unicode_key}]})
        with patch.object(PythonTool, "execute", side_effect=AssertionError("ran tool")):
            blocked = self.run_batch("blocked_reply", factory=offline((escaped_call,)))
        row = blocked.results[0]
        self.assertEqual(row.status, "technical_failure")
        path = self.root / "blocked_reply" / row.report
        self.assertFalse(path.with_name("exchange-01.response.bin").exists())
        self.assertEqual(self.read(path)["result"]["tools"], [])
        for run in ("blocked_reply", "guarded_tool"):
            for artifact in (self.root / run).rglob("*"):
                if artifact.is_file():
                    self.assertNotIn(key.encode(), artifact.read_bytes())
