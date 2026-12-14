"""Target the drill boundaries. The report suite runs the entire drill once."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval import drill_runner as drill


class PolicyEditTests(unittest.TestCase):
    def test_two_local_edits_and_byte_exact_restore_for_lf_and_crlf(self):
        original = (drill.ROOT / drill._SCRIPT).read_bytes().replace(b"\r\n", b"\n")
        for newline in (b"\n", b"\r\n"):
            with self.subTest(newline=newline):
                source = original.replace(b"\n", newline)
                scripts = drill.variants(source)
                self.assertEqual(list(scripts), ["baseline", "broken", "equivalent", "restored"])
                self.assertEqual(scripts["baseline"], source)
                self.assertEqual(scripts["restored"], source)
                first = source.index(b'case "ticket-reconcile":')
                second = source.index(b'case "ticket-reconcile-list":')
                self.assertEqual(scripts["broken"], source[:first]
                                 + b'case "ticket-reconcile": { yield create; return; }'
                                 + newline + b"    " + source[second:])
                swapped = source.replace(b'case "ticket-reconcile":', b"SWAP")
                swapped = swapped.replace(b'case "ticket-reconcile-list":', b'case "ticket-reconcile":')
                self.assertEqual(scripts["equivalent"], swapped.replace(b"SWAP", b'case "ticket-reconcile-list":'))

    def test_missing_duplicate_or_drifted_cases_fail_closed(self):
        source = (drill.ROOT / drill._SCRIPT).read_bytes()
        for changed in (b"", source + drill._LOOKUP, source + drill._LIST, source.replace(drill._LOOKUP, b""),
                        source.replace(b'["get_ticket"', b'["create_ticket"'),
                        source.replace(b'["list_tickets"', b'["get_ticket"')):
            with self.assertRaises(ValueError):
                drill.variants(changed)

    def test_redirected_adapter_and_hardlinked_policy_are_rejected_before_launch(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(drill, "ROOT", Path(folder).resolve()), \
                patch.object(drill, "_SOURCES", (drill._SCRIPT, drill._ADAPTER)), patch.object(drill, "_execute") as run:
            root = drill.ROOT / "output"
            root.mkdir()
            script, adapter = drill.ROOT / drill._SCRIPT, drill.ROOT / drill._ADAPTER
            script.parent.mkdir(parents=True)
            script.write_bytes(b"policy")
            adapter.write_bytes(b'import { ticketPolicy } from "./different.js";')
            with self.assertRaisesRegex(ValueError, "adapter"):
                drill.run_drill(root)
            adapter.write_bytes(b'import { ticketPolicy } from "./ticket-policy.js";')
            (drill.ROOT / "alias").hardlink_to(script)
            with self.assertRaisesRegex(ValueError, "regular file"):
                drill.run_drill(root)
            run.assert_not_called()


class DrillProcessTests(unittest.TestCase):
    def test_regression_exit_after_report_requires_clean_cli_completion(self):
        script = b"""import sys
from pathlib import Path
output = Path(sys.argv[-1])
output.mkdir(parents=True)
(output / 'report.json').write_text('{"status":"compared","errors":[],"exitCode":1}', encoding='utf-8')
"""
        marker = b'print("regression: failed exit=1 comparable=3/3")\n'
        for finish, reason in ((marker + b'raise RuntimeError("private evidence")', "stderr"),
                               (b"raise SystemExit(1)", "stdout"),
                               (b'print("private evidence"); raise SystemExit(1)', "stdout")):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as folder:
                files = {"dsh_eval/__init__.py": b"", "dsh_eval/strategy_regression.py": script + finish}
                with self.assertRaises(drill.DrillProcessError) as raised:
                    drill._compare(Path(folder).resolve(), files, "regression")
                self.assertEqual(str(raised.exception), f"Strategy compare regression exited 1 ({reason})")

    def test_diagnostics_only_accept_fixed_labels_and_integer_exits(self):
        for args in (("capture", "private evidence", 2), ("compare", "baseline", 0),
                     ("private evidence", "regression", 1), ("compare", "regression", True),
                     ("capture", "broken", 2, "private evidence")):
            with self.assertRaisesRegex(ValueError, "^Invalid drill process diagnostic$"):
                drill.DrillProcessError(*args)

    def test_real_cli_uses_clean_checkout_allowlist_and_discards_it(self):
        files = drill._sources()
        launch = subprocess.Popen

        def inspect(command, **options):
            work = options["cwd"]
            self.assertNotEqual(work, drill.ROOT)
            names = {entry.relative_to(work).as_posix() for entry in work.rglob("*") if entry.is_file()}
            self.assertEqual(names, files.keys())
            self.assertFalse({part for name in names for part in name.split("/")}
                             & {"runs", "private-notes", "node_modules", "__pycache__"})
            self.assertLessEqual(options["env"].keys(), {"PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR"})
            self.assertEqual(command[1:], ["-E", "-B", "-S", "-m", "dsh_eval.strategy_regression", "--help"])
            return launch(command, **options)

        with patch.object(subprocess, "Popen", side_effect=inspect) as start:
            self.assertEqual(drill._execute(files, "--help"), 0)
        self.assertFalse(start.call_args.kwargs["cwd"].exists())

    def test_timeout_reaps_real_process_even_when_tree_termination_is_denied(self):
        for denial in (None, ValueError("stop denied")):
            with self.subTest(denial=denial), patch.object(drill, "_TIMEOUT", 0), \
                    patch.object(drill, "stop_process_tree", wraps=drill.stop_process_tree, side_effect=denial), \
                    patch.object(drill, "_reap", wraps=drill._reap) as reap:
                with self.assertRaises(subprocess.TimeoutExpired):
                    drill._execute(drill._sources(), "--help")
                self.assertIsNotNone(reap.call_args.args[0].poll())

    def test_nonzero_exit_during_cleanup_does_not_mask_timeout_or_pass_the_gate(self):
        with patch.object(subprocess, "Popen") as start, \
                patch.object(drill, "stop_process_tree", side_effect=ValueError("cleanup denied")):
            process = start.return_value
            process.poll.return_value = None
            process.send_signal.side_effect = OSError()
            process.wait.side_effect = [subprocess.TimeoutExpired("private evidence", 180), 1]
            with self.assertRaisesRegex(drill.DrillProcessError, "^Strategy compare regression timed out$"):
                drill._compare(drill.ROOT, {}, "regression")
            process.wait.assert_called_with(timeout=30)
            process.kill.assert_not_called()
            self.assertFalse(start.call_args.kwargs["cwd"].exists())

    def test_interrupt_survives_failed_tree_cleanup(self):
        def wait(timeout):
            if timeout == drill._TIMEOUT:
                raise KeyboardInterrupt
            if timeout == 5:
                return -1
            raise subprocess.TimeoutExpired("drill", timeout)

        with patch.object(subprocess, "Popen") as start, \
                patch.object(drill, "stop_process_tree", side_effect=ValueError("cleanup denied")):
            process = start.return_value
            process.poll.return_value = None
            process.wait.side_effect = wait
            with self.assertRaises(KeyboardInterrupt):
                drill._execute(drill._sources(), "--help")
            process.kill.assert_called_once()
            self.assertFalse(start.call_args.kwargs["cwd"].exists())

    def test_child_interrupt_and_staged_policy_drift(self):
        source = drill._sources()
        with patch.object(subprocess, "Popen") as start:
            start.return_value.wait.return_value = 130
            with self.assertRaises(KeyboardInterrupt):
                drill._execute(source, "--help")

            def change(timeout):
                (start.call_args.kwargs["cwd"] / drill._SCRIPT).write_bytes(b"drift")
                return 0

            start.return_value.wait.side_effect = change
            with self.assertRaisesRegex(ValueError, "Unexpected bytes"):
                drill._execute(source, "--help")
        self.assertEqual(drill._sources(), source)

    def test_capture_error_stops_before_any_comparison(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(drill, "_execute", return_value=2) as run:
            root = Path(folder).resolve()
            with self.assertRaisesRegex(drill.DrillProcessError, "capture baseline exited 2"):
                drill.run_drill(root)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[1:], ("capture", "--policy", "ticket-reconcile",
                                                      "--output-dir", root / "baseline"))

    def test_process_exit_must_match_report_and_scenario_including_incomplete(self):
        report = {"status": "compared", "errors": [], "exitCode": 2}
        with tempfile.TemporaryDirectory() as folder, patch.object(drill, "_execute") as run:
            root = Path(folder).resolve()
            output = root / "comparisons/incomplete"
            output.mkdir(parents=True)
            for code, change in ((0, {}), (1, {}), (2, {"exitCode": 0}), (2, {"status": "invalid_source"}),
                                 (2, {"errors": [{"code": "source_changed"}]})):
                run.return_value = code
                (output / "report.json").write_text(json.dumps({**report, **change}), encoding="utf-8")
                with self.assertRaisesRegex(drill.DrillProcessError, f"compare incomplete exited {code}"):
                    drill._compare(root, {}, "incomplete")
            (output / "report.json").write_bytes(b"private evidence")
            with self.assertRaisesRegex(drill.DrillProcessError, r"compare incomplete exited 2 \(report\)"):
                drill._compare(root, {}, "incomplete")
            self.assertEqual(run.call_args.args[1:], ("compare", "--baseline", root / "baseline",
                                                      "--candidate", root / "incomplete", "--budget", 3,
                                                      "--output-dir", output))
