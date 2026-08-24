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


SHA256 = re.compile(r"^[0-9a-f]{64}$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Restore the verified backup from a promoted behavior baseline."
    )
    parser.add_argument("target", type=Path, metavar="BASELINE")
    parser.add_argument("--backup", required=True, type=Path, metavar="FILE")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="confirm restoration after verification and recovery-snapshot creation",
    )
    return parser.parse_args()


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path, label: str) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as error:
        raise ValueError(f"could not read {label}: {error}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{label} is invalid JSON: {error.msg}") from error
    if (
        not isinstance(document, dict)
        or type(document.get("schema_version")) is not int
        or document["schema_version"] != 1
        or not isinstance(document.get("groups"), list)
        or not document["groups"]
    ):
        raise ValueError(f"{label} has an unsupported baseline schema")
    return document


def create_recovery_snapshot(target: Path, stamp: str) -> Path:
    recovery = target.with_name(f"{target.name}.before-rollback-{stamp}")
    descriptor = os.open(recovery, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as destination, target.open("rb") as source:
            shutil.copyfileobj(source, destination)
            destination.flush()
            os.fsync(destination.fileno())
    except Exception:
        recovery.unlink(missing_ok=True)
        raise
    return recovery


def restore_atomic(target: Path, backup: Path, mode: int) -> None:
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            with backup.open("rb") as source:
                shutil.copyfileobj(source, temporary)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.chmod(temporary_name, mode)
        os.replace(temporary_name, target)
        temporary_name = None
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def rollback(target: Path, backup: Path, confirmed: bool) -> Path:
    target = Path(os.path.abspath(target.expanduser()))
    backup = Path(os.path.abspath(backup.expanduser()))
    if not confirmed:
        raise ValueError("rollback requires --confirm")
    if target.is_symlink() or backup.is_symlink():
        raise ValueError("target and backup must not be symbolic links")
    if not target.is_file() or not backup.is_file():
        raise ValueError("target and backup must be regular files")
    if target.parent != backup.parent:
        raise ValueError("backup must be beside the target baseline")

    current = load_json(target, "target baseline")
    load_json(backup, "backup baseline")
    promotion = current.get("promotion")
    if not isinstance(promotion, dict):
        raise ValueError("target baseline has no rollback provenance")
    expected_name = promotion.get("previous_baseline_backup")
    expected_digest = promotion.get("previous_baseline_sha256")
    if expected_name != backup.name:
        raise ValueError("backup does not match the target promotion record")
    if not isinstance(expected_digest, str) or SHA256.fullmatch(expected_digest) is None:
        raise ValueError("target promotion record has no valid previous-baseline digest")
    if file_digest(backup) != expected_digest:
        raise ValueError("backup digest does not match the target promotion record")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    mode = target.stat().st_mode & 0o777
    recovery = create_recovery_snapshot(target, stamp)
    restore_atomic(target, backup, mode)
    if file_digest(target) != expected_digest:
        raise OSError("restored baseline failed digest verification")
    return recovery


def main() -> int:
    args = parse_args()
    try:
        target = Path(os.path.abspath(args.target.expanduser()))
        recovery = rollback(target, args.backup, args.confirm)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"Restored baseline: {target}")
    print(f"Pre-rollback recovery snapshot: {recovery}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
