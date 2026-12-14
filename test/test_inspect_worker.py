"""Real Node pipes, synthetic recordings and deliberately faulty worker replies."""
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from dsh_eval import inspect_worker
from dsh_eval.inspect_worker import InspectorWorker, InspectWorkerError


ROOT = Path(__file__).resolve().parents[1]
ECHO = """
import { createInterface } from "node:readline";
for await (const line of createInterface({input: process.stdin})) {
    const {inspectProtocolVersion, requestId, runDir} = JSON.parse(line);
    const runManifest = {formatVersion: null, outcome: "unverified", state: null,
                         expectedSessionCount: null, reasons: ["Missing"]};
    const report = {runDir, outcome: "unverified", exitCode: 2, reasons: ["Missing"], sessions: [], runManifest};
    const reply = {inspectProtocolVersion, requestId, report};
    process.stdout.write(JSON.stringify(reply) + "\\n");
}
"""


class InspectorWorkerTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory(prefix="dsh-inspect-"))
        self.directory = Path(temporary) / "合成 记录 & test"
        self.directory.mkdir()

    def script(self, source):
        # Fault injection replaces the fixed script in this test process only.
        path = self.directory / "fixture.mjs"
        path.write_text(source, encoding="utf-8")
        return patch.object(inspect_worker, "_SCRIPT", path)

    def assert_reaped(self, process):
        self.assertIsNotNone(process.poll())
        self.assertTrue(process.stdin.closed)
        self.assertTrue(process.stdout.closed)

    def test_same_worker_matches_fresh_inspection_after_each_change(self):
        source = """
import { recordExample } from "./scripts/demo-eval.js";
import { readFile } from "node:fs/promises";
const base = "fixtures/evaluation/read-project";
const events = JSON.parse(await readFile(base + ".events.json", "utf8"));
console.log(JSON.stringify(await recordExample(base + ".case.json", events, process.argv[1])));
"""
        recorded = subprocess.run(["node", "--input-type=module", "-e", source, str(self.directory)],
                                  cwd=ROOT, capture_output=True, timeout=30, check=True)
        directory = Path(json.loads(recorded.stdout)["evidencePath"]).parent
        trace = next(directory.glob("*.jsonl"))
        original = trace.read_bytes()
        with InspectorWorker() as worker:
            self.assertEqual(worker.starts, 0)
            with self.assertRaises(AttributeError):
                worker.starts = 7
            for code, path in ((0, directory), (1, directory), (2, self.directory), (0, directory)):
                trace.write_bytes(original[:-1] if code == 1 else original)
                once = subprocess.run(["node", str(ROOT / "scripts/inspect.js"), "--run", str(path)],
                                      capture_output=True, timeout=30)
                self.assertEqual(once.returncode, code)
                self.assertEqual(worker.inspect(path), json.loads(once.stdout))
            self.assertEqual(worker.starts, 1)
            process = worker._process
        worker.close()
        self.assert_reaped(process)
        self.assertEqual(process.returncode, 0)

    def test_corrupt_frames_never_echo_payload_or_retry(self):
        report = {"runDir": str(self.directory), "outcome": "unverified", "exitCode": 2,
                  "reasons": ["PRIVATE"], "sessions": [],
                  "runManifest": {"formatVersion": None, "outcome": "unverified", "state": None,
                                  "expectedSessionCount": None, "reasons": ["Missing"]}}
        frame = {"inspectProtocolVersion": 1, "requestId": 1, "report": report}
        bad = [*({**frame, field: value} for field in ("requestId", "inspectProtocolVersion")
                 for value in (True, 1.0, 2)),
               {**frame, "extra": 0}, {**frame, "report": None},
               {**frame, "report": {**report, "runDir": "PRIVATE"}},
               {**frame, "report": {**report, "outcome": "invalid", "exitCode": True}},
               {**frame, "report": {**report, "exitCode": 0}}]
        lines = [(json.dumps(value) + "\n").encode() for value in bad]
        valid = (json.dumps(frame) + "\n").encode()
        lines.extend([b"\xff\n", b"PRIVATE\n", b'{"requestId":1,' + valid[1:],
                      valid.replace(b'"PRIVATE"', b"NaN"), valid + valid])
        with InspectorWorker() as worker:
            for count, payload in enumerate(lines, 1):
                source = f'process.stdin.on("data", () => process.stdout.write(Buffer.from("{payload.hex()}", "hex")));'
                with self.subTest(index=count), self.script(source), self.assertRaises(InspectWorkerError) as raised:
                    worker.inspect(self.directory)
                self.assertNotIn("PRIVATE", str(raised.exception))
                self.assertNotIn(str(self.directory), str(raised.exception))
                self.assertEqual(worker.starts, count)
                self.assertIsNone(worker._process)
            self.assertEqual(worker.inspect(self.directory)["exitCode"], 2)
            self.assertEqual(worker.starts, len(lines) + 1)

    def test_stale_reply_for_same_directory_is_not_reused(self):
        with InspectorWorker() as worker:
            with self.script(ECHO.replace("requestId, report", "requestId: 1, report")):
                worker.inspect(self.directory)
                process = worker._process
                with self.assertRaises(InspectWorkerError):
                    worker.inspect(self.directory)
                self.assert_reaped(process)
                self.assertEqual(worker.starts, 1)
            self.assertEqual(worker.inspect(self.directory)["exitCode"], 2)
            self.assertEqual(worker.starts, 2)

    def test_abrupt_exit_invalidates_one_request_then_restarts_at_one(self):
        with InspectorWorker() as worker:
            worker.inspect(self.directory)
            process = worker._process
            process.kill()
            process.wait(timeout=2)
            with self.assertRaises(InspectWorkerError):
                worker.inspect(self.directory)
            self.assertEqual(worker.starts, 1)
            self.assert_reaped(process)
            self.assertEqual(worker.inspect(self.directory)["exitCode"], 2)
            self.assertEqual(worker.starts, 2)

    def test_exit_during_parsing_invalidates_current_reply(self):
        with self.script(ECHO), InspectorWorker() as worker:
            worker._start()
            process = worker._process

            def parse(line):
                process.stdin.close()
                self.assertEqual(process.wait(timeout=2), 0)
                return json.loads(line)

            with patch.object(inspect_worker, "parse_json", side_effect=parse):
                with self.assertRaisesRegex(InspectWorkerError, "exited"):
                    worker.inspect(self.directory)
            self.assert_reaped(process)
            self.assertEqual(worker.starts, 1)

    def test_trailing_byte_after_full_frame_invalidates_current_reply(self):
        # One real pipe write. The reader can only take the first 2048 bytes in its frame.
        source = ECHO.replace(' + "\\n");', ' + " ".repeat(2047 - Buffer.byteLength(JSON.stringify(reply))) + "\\nX");')
        with self.script(source), patch.object(inspect_worker, "_RESPONSE_LIMIT", 2048), InspectorWorker() as worker:
            worker._start()
            process = worker._process
            with self.assertRaisesRegex(InspectWorkerError, "Unexpected inspect worker output"):
                worker.inspect(self.directory)
            self.assert_reaped(process)
            self.assertEqual(worker.starts, 1)

    def test_timeout_covers_backpressured_stdin_and_partial_stdout(self):
        for path, body in ((str(self.directory) + "x" * 800000, ""),
                           (self.directory, 'process.stdin.on("data", () => process.stdout.write("{"));')):
            with self.subTest(length=len(str(path))), InspectorWorker(timeout=0.25) as worker:
                with self.script(body + "\nsetTimeout(() => process.exit(3), 6000);"):
                    worker._start()
                    process = worker._process
                    before = time.monotonic()
                    with self.assertRaisesRegex(InspectWorkerError, "timed out"):
                        worker.inspect(path)
                    self.assertLess(time.monotonic() - before, 4)
                    self.assert_reaped(process)
                    self.assertEqual(worker.starts, 1)

    def test_byte_limits_include_lf_and_large_frames_survive_partial_io(self):
        base = str(self.directory)
        request = {"inspectProtocolVersion": 1, "requestId": 1, "runDir": base}
        length = len((json.dumps(request, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
        path = base + "a" * (1024 * 1024 - length)
        with self.script(ECHO), InspectorWorker() as worker:
            with self.assertRaisesRegex(InspectWorkerError, "too large"):
                worker.inspect(path + "a")
            self.assertEqual(worker.starts, 0)
            self.assertEqual(worker.inspect(path)["runDir"], path)
            self.assertEqual(worker.starts, 1)
        for extra in (0, 1):
            source = ECHO.replace("JSON.stringify(reply)",
                                  f'JSON.stringify(reply) + " ".repeat(16777215 + {extra} - Buffer.byteLength(JSON.stringify(reply)))')
            with self.script(source), InspectorWorker() as worker:
                if extra:
                    with self.assertRaisesRegex(InspectWorkerError, "too large"):
                        worker.inspect(ROOT)
                else:
                    self.assertEqual(worker.inspect(ROOT)["runDir"], str(ROOT))

    def test_reentry_cannot_interleave_requests_or_close_an_active_worker(self):
        def parse(line):
            with self.assertRaisesRegex(InspectWorkerError, "busy"):
                worker.inspect(self.directory)
            with self.assertRaisesRegex(InspectWorkerError, "busy"):
                worker.close()
            return json.loads(line)

        with InspectorWorker() as worker:
            with patch.object(inspect_worker, "parse_json", side_effect=parse):
                self.assertEqual(worker.inspect(self.directory)["exitCode"], 2)
            self.assertEqual(worker.inspect(self.directory)["exitCode"], 2)
            self.assertEqual(worker.starts, 1)

    def test_keyboard_interrupt_during_reply_reaps_process_and_propagates(self):
        with InspectorWorker() as worker:
            worker.inspect(self.directory)
            process = worker._process
            with patch.object(inspect_worker, "parse_json", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                worker.inspect(self.directory)
            self.assert_reaped(process)
            self.assertEqual(worker.starts, 1)

    def test_close_checks_exit_and_trailing_output_and_keeps_body_exception(self):
        for tail in ('process.stdout.write("PRIVATE");', "process.exitCode = 3;"):
            with self.script(ECHO + tail), self.assertRaisesRegex(InspectWorkerError, "shut down"), InspectorWorker() as worker:
                worker.inspect(self.directory)
                process = worker._process
            self.assert_reaped(process)
            worker.close()
        with self.script(ECHO + "process.exitCode = 3;"), self.assertRaises(KeyboardInterrupt), InspectorWorker() as worker:
            worker.inspect(self.directory)
            process = worker._process
            raise KeyboardInterrupt
        self.assert_reaped(process)

    def test_failed_kill_blocks_replacement_until_cleanup_and_preserves_interrupt(self):
        for failure in (ValueError("PRIVATE"), KeyboardInterrupt()):
            with self.script("setTimeout(() => process.exit(3), 10000);"), InspectorWorker() as worker:
                worker._start()
                process = worker._process
                with patch.object(process, "kill", side_effect=OSError("PRIVATE")) as kill, \
                        patch.object(inspect_worker, "_exchange", side_effect=failure):
                    with self.assertRaises(InspectWorkerError if isinstance(failure, ValueError) else KeyboardInterrupt):
                        worker.inspect(self.directory)
                    self.assertEqual(kill.call_count, 2)
                    with self.assertRaisesRegex(InspectWorkerError, "confirm inspect worker cleanup"):
                        worker.inspect(self.directory)
                    self.assertEqual(worker.starts, 1)
            self.assert_reaped(process)

    def test_failed_pipe_close_still_reaps_child_and_closes_other_pipe(self):
        for name in ("stdin", "stdout"):
            with self.script("setTimeout(() => process.exit(3), 10000);"), InspectorWorker() as worker:
                worker._start()
                process = worker._process
                with patch.object(getattr(process, name), "close", side_effect=OSError("PRIVATE")), \
                        patch.object(inspect_worker, "_exchange", side_effect=KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        worker.inspect(self.directory)
                    self.assertIsNotNone(process.poll())
                    self.assertTrue((process.stdout if name == "stdin" else process.stdin).closed)
                    with self.assertRaisesRegex(InspectWorkerError, "confirm inspect worker cleanup"):
                        worker.inspect(self.directory)
                    self.assertEqual(worker.starts, 1)
            self.assert_reaped(process)

    def test_unconfirmed_wait_is_bounded_and_close_can_retry(self):
        with self.script("setTimeout(() => process.exit(3), 10000);"), InspectorWorker() as worker:
            worker._start()
            process = worker._process
            with patch.object(process, "poll", return_value=None), patch.object(process, "kill"), \
                    patch.object(process, "wait", side_effect=subprocess.TimeoutExpired("PRIVATE", 1)) as wait:
                with self.assertRaisesRegex(InspectWorkerError, "confirm inspect worker cleanup"):
                    worker.close()
                self.assertEqual(wait.call_count, 3)
                self.assertTrue(all(0 < call.kwargs["timeout"] <= 1 for call in wait.call_args_list))
                with self.assertRaisesRegex(InspectWorkerError, "confirm inspect worker cleanup"):
                    worker.inspect(self.directory)
                self.assertEqual(worker.starts, 1)
        self.assert_reaped(process)

    def test_invalid_timeout_and_launch_failure(self):
        for value in (True, 0, -1, float("inf"), float("nan"), "30"):
            with self.assertRaises(ValueError):
                InspectorWorker(timeout=value)
        with InspectorWorker() as worker, patch.object(subprocess, "Popen", side_effect=OSError("PRIVATE")):
            with self.assertRaisesRegex(InspectWorkerError, "^Cannot communicate with inspect worker$"):
                worker.inspect(self.directory)
            self.assertEqual(worker.starts, 0)

    def test_invalid_directory_arguments_are_rejected_before_expansion_or_launch(self):
        with InspectorWorker() as worker:
            for path in ("", "--run", "PRIVATE\0suffix", b"PRIVATE"):
                with self.subTest(path=path), self.assertRaisesRegex(InspectWorkerError, "^Invalid inspect directory$"):
                    worker.inspect(path)
                self.assertEqual(worker.starts, 0)
