#!/usr/bin/env python3

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


RUN_NAME = re.compile(
    r"^\d{8}T\d{6}Z-(codex|claude)-"
    r"(bugfix|review|ambiguity|scope|all)-trials[1-5]-\d+$"
)


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_existing_baseline(path: Path) -> None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as error:
        raise ValueError(f"could not read existing baseline: {error}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"existing baseline is invalid JSON: {error.msg}") from error
    if (
        not isinstance(document, dict)
        or type(document.get("schema_version")) is not int
        or document["schema_version"] != 1
        or not isinstance(document.get("groups"), list)
        or not document["groups"]
    ):
        raise ValueError("existing target has an unsupported baseline schema")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Promote a completed passing behavior-evaluation run to a baseline."
    )
    parser.add_argument("run_directory", type=Path, metavar="RUN_DIR")
    parser.add_argument("--target", required=True, type=Path, metavar="FILE")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="replace an existing target after creating a timestamped backup",
    )
    return parser.parse_args()


def load_passing_report(run_directory: Path) -> dict:
    if not run_directory.is_dir() or RUN_NAME.fullmatch(run_directory.name) is None:
        raise ValueError("source must be a completed retained run directory")
    required = ["run.log", "results.jsonl", "report.json"]
    missing = [name for name in required if not (run_directory / name).is_file()]
    if missing:
        raise ValueError(f"source run is incomplete: missing {', '.join(missing)}")

    try:
        log = (run_directory / "run.log").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise ValueError(f"could not read source run log: {error}") from error
    statuses = re.findall(r"^status=(\d+)$", log, re.MULTILINE)
    if statuses and statuses[-1] != "0":
        raise ValueError("source run did not complete successfully")

    report_path = run_directory / "report.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as error:
        raise ValueError(f"could not read source report: {error}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"source report is invalid JSON: {error.msg}") from error
    if (
        not isinstance(report, dict)
        or type(report.get("schema_version")) is not int
        or report["schema_version"] != 1
    ):
        raise ValueError("source report has an unsupported schema")
    groups = report.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("source report must contain at least one group")
    baseline = report.get("baseline")
    if not isinstance(baseline, dict):
        raise ValueError("source report was not evaluated against a baseline")
    if (
        type(baseline.get("regression_count")) is not int
        or type(baseline.get("unmatched_group_count")) is not int
        or baseline["regression_count"] != 0
        or baseline["unmatched_group_count"] != 0
    ):
        raise ValueError("source report did not pass its baseline gate")
    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            raise ValueError(f"source report group {index} is invalid")
        comparison = group.get("baseline_comparison")
        if not isinstance(comparison, dict) or comparison.get("status") != "pass":
            raise ValueError(f"source report group {index} did not pass its baseline gate")
    return report


def create_backup(target: Path, stamp: str) -> Path:
    backup = target.with_name(f"{target.name}.bak-{stamp}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        descriptor = os.open(backup, flags, 0o600)
        with os.fdopen(descriptor, "wb") as destination, target.open("rb") as source:
            shutil.copyfileobj(source, destination)
            destination.flush()
            os.fsync(destination.fileno())
    except Exception:
        backup.unlink(missing_ok=True)
        raise
    return backup


def write_atomic(target: Path, report: dict, mode: int) -> None:
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            json.dump(report, temporary, indent=2)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.chmod(temporary_name, mode)
        os.replace(temporary_name, target)
        temporary_name = None
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def promote(run_directory: Path, target: Path, replace: bool) -> Path | None:
    run_directory = run_directory.expanduser().resolve()
    target = Path(os.path.abspath(target.expanduser()))
    report = load_passing_report(run_directory)
    if target.is_symlink():
        raise ValueError("target must not be a symbolic link")
    if not target.parent.is_dir():
        raise ValueError("target parent directory does not exist")
    if not os.access(target.parent, os.W_OK):
        raise ValueError("target parent directory is not writable")
    if target.exists() and not target.is_file():
        raise ValueError("target exists but is not a regular file")
    if target.exists() and not replace:
        raise ValueError("target already exists; use --replace to preserve and replace it")
    if target.exists():
        validate_existing_baseline(target)

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    previous_digest = file_digest(target) if target.exists() else None
    source_report_digest = file_digest(run_directory / "report.json")
    source_results_digest = file_digest(run_directory / "results.jsonl")
    mode = target.stat().st_mode & 0o777 if target.exists() else 0o644
    backup = create_backup(target, stamp) if target.exists() else None
    if backup is not None and file_digest(backup) != previous_digest:
        raise OSError("backup digest changed while preparing promotion")
    report["promotion"] = {
        "promoted_at": now.isoformat().replace("+00:00", "Z"),
        "source_run_directory": str(run_directory),
        "source_report_sha256": source_report_digest,
        "source_results_sha256": source_results_digest,
        "previous_baseline_sha256": previous_digest,
        "previous_baseline_backup": backup.name if backup is not None else None,
    }
    write_atomic(target, report, mode)
    return backup


def main() -> int:
    args = parse_args()
    try:
        target = Path(os.path.abspath(args.target.expanduser()))
        backup = promote(args.run_directory, target, args.replace)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"Promoted baseline: {target}")
    if backup is not None:
        print(f"Previous baseline backup: {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
