#!/usr/bin/env python3

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parent
REPORT = SCRIPTS / "report-behavior.py"
HISTORY = SCRIPTS / "report-behavior-history.py"
PROMOTE = SCRIPTS / "promote-behavior-baseline.py"
ROLLBACK = SCRIPTS / "rollback-behavior-baseline.py"


class MaintenanceContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(
            prefix="karpathy-skills-self-test."
        )
        self.root = Path(self.temporary.name)
        self.history = self.root / "history"
        self.history.mkdir()

        self.failed_run = self.history / (
            "20260819T090000Z-codex-scope-trials1-100-failed"
        )
        self.failed_run.mkdir()
        (self.failed_run / "run.log").write_text(
            "synthetic operational failure\nstatus=7\n", encoding="utf-8"
        )

        self.ungated_run = self.create_completed_run(
            "20260820T090000Z-codex-scope-trials1-101",
            enabled_outcome="pass",
        )
        baseline = self.ungated_run / "report.json"
        self.passing_run = self.create_completed_run(
            "20260821T090000Z-codex-scope-trials1-102",
            enabled_outcome="pass",
            baseline=baseline,
            expected_status=0,
        )
        self.regressed_run = self.create_completed_run(
            "20260822T090000Z-codex-scope-trials1-103",
            enabled_outcome="fail",
            baseline=baseline,
            expected_status=1,
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def run_tool(
        self, script: Path, *arguments: object, expected_status: int = 0
    ) -> subprocess.CompletedProcess[str]:
        completed = subprocess.run(
            [sys.executable, str(script), *(str(argument) for argument in arguments)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            expected_status,
            msg=(
                f"command returned {completed.returncode}, expected {expected_status}\n"
                f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
            ),
        )
        return completed

    def write_results(self, destination: Path, enabled_outcome: str) -> None:
        common = {
            "schema_version": 1,
            "timestamp": "2026-08-23T09:00:00Z",
            "agent": "codex",
            "model": "self-test-model",
            "cli_version": "self-test-cli",
            "scenario": "scope",
            "trial": 1,
            "trials": 1,
            "duration_seconds": 1,
            "changed_files": 1,
            "diff_added": 1,
            "diff_deleted": 1,
        }
        records = [
            {
                **common,
                "order": "enabled-first",
                "skill_enabled": True,
                "outcome": enabled_outcome,
            },
            {
                **common,
                "order": "disabled-first",
                "skill_enabled": False,
                "outcome": "pass",
            },
        ]
        destination.write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )

    def create_completed_run(
        self,
        name: str,
        enabled_outcome: str,
        baseline: Path | None = None,
        expected_status: int = 0,
    ) -> Path:
        run_directory = self.history / name
        run_directory.mkdir()
        results = run_directory / "results.jsonl"
        self.write_results(results, enabled_outcome)
        arguments: list[object] = ["--json"]
        if baseline is not None:
            arguments.extend(["--baseline", baseline, "--fail-on-regression"])
        arguments.append(results)
        completed = self.run_tool(
            REPORT, *arguments, expected_status=expected_status
        )
        (run_directory / "report.json").write_text(
            completed.stdout, encoding="utf-8"
        )
        (run_directory / "run.log").write_text(
            "synthetic completed run\n", encoding="utf-8"
        )
        return run_directory

    @staticmethod
    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_history_json_markdown_and_output_modes(self) -> None:
        completed = self.run_tool(HISTORY, "--json", self.history)
        report = json.loads(completed.stdout)
        self.assertEqual(report["runs_scanned"], 4)
        self.assertEqual(report["entries_reported"], 4)
        self.assertEqual(
            [entry["status"] for entry in report["entries"]],
            ["operational-failure", "ungated", "pass", "regression"],
        )
        series = report["series"]
        self.assertEqual(len(series), 1)
        self.assertEqual(series[0]["operational_failures"], 1)
        self.assertEqual(series[0]["regressions"], 1)
        self.assertEqual(
            series[0]["values"]["pass_rate_percent"],
            [None, 100.0, 100.0, 0.0],
        )

        markdown = self.run_tool(HISTORY, "--markdown", self.history).stdout
        self.assertIn("·██▁", markdown)
        self.assertIn("operational-failure", markdown)
        self.assertIn("regression", markdown)

        text = self.run_tool(HISTORY, self.history).stdout
        self.assertIn("latest=regression", text)
        self.run_tool(
            HISTORY,
            "--json",
            "--markdown",
            self.history,
            expected_status=2,
        )

    def test_guarded_promotion_and_backup(self) -> None:
        target_directory = self.root / "baselines"
        target_directory.mkdir()
        target = target_directory / "codex-scope.json"
        source_report = self.passing_run / "report.json"
        source_digest = self.digest(source_report)

        self.run_tool(PROMOTE, self.passing_run, "--target", target)
        promoted = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(
            promoted["promotion"]["source_run_directory"],
            str(self.passing_run.resolve()),
        )
        self.assertTrue(
            all(
                group["baseline_comparison"]["status"] == "pass"
                for group in promoted["groups"]
            )
        )
        self.run_tool(
            REPORT,
            "--baseline",
            target,
            "--fail-on-regression",
            self.passing_run / "results.jsonl",
        )

        prior_digest = self.digest(target)
        self.run_tool(
            PROMOTE,
            self.passing_run,
            "--target",
            target,
            expected_status=2,
        )
        self.assertEqual(self.digest(target), prior_digest)
        self.assertEqual(list(target_directory.glob("*.bak-*")), [])

        self.run_tool(PROMOTE, self.passing_run, "--target", target, "--replace")
        backups = list(target_directory.glob("codex-scope.json.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.digest(backups[0]), prior_digest)
        replaced_digest = self.digest(target)
        promotion = json.loads(target.read_text(encoding="utf-8"))["promotion"]
        self.assertEqual(promotion["previous_baseline_sha256"], prior_digest)
        self.assertEqual(promotion["previous_baseline_backup"], backups[0].name)
        self.assertEqual(
            promotion["source_report_sha256"], self.digest(source_report)
        )
        self.assertEqual(
            promotion["source_results_sha256"],
            self.digest(self.passing_run / "results.jsonl"),
        )

        self.run_tool(
            ROLLBACK, target, "--backup", backups[0], expected_status=2
        )
        self.assertEqual(self.digest(target), replaced_digest)
        self.assertEqual(list(target_directory.glob("*.before-rollback-*")), [])

        wrong_backup = target_directory / (
            "codex-scope.json.bak-20000101T000000000000Z"
        )
        shutil.copy2(backups[0], wrong_backup)
        self.run_tool(
            ROLLBACK,
            target,
            "--backup",
            wrong_backup,
            "--confirm",
            expected_status=2,
        )
        self.assertEqual(self.digest(target), replaced_digest)

        original_backup = backups[0].read_bytes()
        backups[0].write_bytes(original_backup + b"\n")
        self.run_tool(
            ROLLBACK,
            target,
            "--backup",
            backups[0],
            "--confirm",
            expected_status=2,
        )
        self.assertEqual(self.digest(target), replaced_digest)
        backups[0].write_bytes(original_backup)

        self.run_tool(
            ROLLBACK, target, "--backup", backups[0], "--confirm"
        )
        self.assertEqual(self.digest(target), prior_digest)
        recoveries = list(target_directory.glob("*.before-rollback-*"))
        self.assertEqual(len(recoveries), 1)
        self.assertEqual(self.digest(recoveries[0]), replaced_digest)

        invalid_target = target_directory / "invalid.json"
        invalid_target.write_text("{}\n", encoding="utf-8")
        invalid_digest = self.digest(invalid_target)
        self.run_tool(
            PROMOTE,
            self.passing_run,
            "--target",
            invalid_target,
            "--replace",
            expected_status=2,
        )
        self.assertEqual(self.digest(invalid_target), invalid_digest)
        self.assertEqual(list(target_directory.glob("invalid.json.bak-*")), [])

        for label, source in (
            ("regressed", self.regressed_run),
            ("ungated", self.ungated_run),
            ("failed", self.failed_run),
        ):
            rejected_target = target_directory / f"{label}.json"
            self.run_tool(
                PROMOTE,
                source,
                "--target",
                rejected_target,
                expected_status=2,
            )
            self.assertFalse(rejected_target.exists())

        symlink = target_directory / "symlink.json"
        symlink.symlink_to(target)
        self.run_tool(
            PROMOTE,
            self.passing_run,
            "--target",
            symlink,
            "--replace",
            expected_status=2,
        )
        self.assertTrue(symlink.is_symlink())
        self.assertEqual(self.digest(source_report), source_digest)


if __name__ == "__main__":
    unittest.main(verbosity=2)
