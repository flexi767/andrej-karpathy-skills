#!/usr/bin/env python3

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path


SCENARIOS = {"bugfix", "review", "ambiguity", "scope"}
ORDERS = {"enabled-first", "disabled-first"}


def nonnegative_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a number") from error
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return number


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Summarize Karpathy skill A/B evaluation JSONL records."
    )
    parser.add_argument(
        "--json", action="store_true", help="emit the aggregate report as JSON"
    )
    parser.add_argument(
        "--baseline", type=Path, help="compare against a prior --json report"
    )
    parser.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="exit 1 when a baseline regression or unmatched group is found",
    )
    parser.add_argument(
        "--max-pass-rate-drop",
        type=nonnegative_float,
        default=0.0,
        metavar="POINTS",
        help="allowed enabled pass-rate drop in percentage points (default: 0)",
    )
    parser.add_argument(
        "--max-duration-increase",
        type=nonnegative_float,
        default=None,
        metavar="SECONDS",
        help="gate enabled average-duration growth (disabled by default)",
    )
    parser.add_argument(
        "--max-files-increase",
        type=nonnegative_float,
        default=0.0,
        metavar="COUNT",
        help="allowed enabled average changed-file increase (default: 0)",
    )
    parser.add_argument(
        "--max-diff-increase",
        type=nonnegative_float,
        default=0.0,
        metavar="LINES",
        help="allowed enabled average diff-line increase (default: 0)",
    )
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE")
    args = parser.parse_args()
    thresholds_changed = args.max_duration_increase is not None or any(
        value != 0
        for value in (
            args.max_pass_rate_drop,
            args.max_files_increase,
            args.max_diff_increase,
        )
    )
    if args.baseline is None and (args.fail_on_regression or thresholds_changed):
        parser.error("regression options require --baseline")
    return args


def require(record: dict, key: str, expected: type, location: str):
    value = record.get(key)
    if type(value) is not expected:
        raise ValueError(f"{location}: {key} must be {expected.__name__}")
    return value


def require_nonnegative_int(record: dict, key: str, location: str) -> int:
    value = require(record, key, int, location)
    if value < 0:
        raise ValueError(f"{location}: {key} must be nonnegative")
    return value


def require_optional_nonnegative_int(
    record: dict, key: str, location: str
) -> int | None:
    if key not in record:
        raise ValueError(f"{location}: missing required field {key}")
    value = record.get(key)
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError(f"{location}: {key} must be null or a nonnegative integer")
    return value


def validate_record(record: object, location: str) -> dict:
    if not isinstance(record, dict):
        raise ValueError(f"{location}: record must be a JSON object")
    if type(record.get("schema_version")) is not int or record["schema_version"] != 1:
        raise ValueError(f"{location}: unsupported schema_version")

    timestamp = require(record, "timestamp", str, location)
    agent = require(record, "agent", str, location)
    cli_version = require(record, "cli_version", str, location)
    scenario = require(record, "scenario", str, location)
    order = require(record, "order", str, location)
    skill_enabled = require(record, "skill_enabled", bool, location)
    outcome = require(record, "outcome", str, location)
    trial = require_nonnegative_int(record, "trial", location)
    trials = require_nonnegative_int(record, "trials", location)
    duration = require_nonnegative_int(record, "duration_seconds", location)
    changed_files = require_optional_nonnegative_int(record, "changed_files", location)
    diff_added = require_optional_nonnegative_int(record, "diff_added", location)
    diff_deleted = require_optional_nonnegative_int(record, "diff_deleted", location)
    if "model" not in record:
        raise ValueError(f"{location}: missing required field model")
    model = record["model"]

    if not timestamp or not cli_version:
        raise ValueError(f"{location}: timestamp and cli_version must not be empty")
    if agent not in {"codex", "claude"}:
        raise ValueError(f"{location}: unsupported agent {agent!r}")
    if model is not None and (not isinstance(model, str) or not model):
        raise ValueError(f"{location}: model must be null or a nonempty string")
    if scenario not in SCENARIOS:
        raise ValueError(f"{location}: unsupported scenario {scenario!r}")
    if order not in ORDERS:
        raise ValueError(f"{location}: unsupported order {order!r}")
    if outcome not in {"pass", "fail"}:
        raise ValueError(f"{location}: outcome must be 'pass' or 'fail'")
    if trial < 1 or trials < 1 or trial > trials:
        raise ValueError(f"{location}: trial must be between 1 and trials")
    if (diff_added is None) != (diff_deleted is None):
        raise ValueError(f"{location}: diff_added and diff_deleted must both be null or integers")

    return {
        "agent": agent,
        "model": model,
        "cli_version": cli_version,
        "scenario": scenario,
        "skill_enabled": skill_enabled,
        "outcome": outcome,
        "duration_seconds": duration,
        "changed_files": changed_files,
        "diff_total": None if diff_added is None else diff_added + diff_deleted,
    }


def read_records(paths: list[Path]) -> list[dict]:
    records = []
    for path in paths:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as error:
            raise ValueError(f"{path}: {error.strerror}") from error
        except UnicodeError as error:
            raise ValueError(f"{path}: input must be UTF-8") from error
        for line_number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            location = f"{path}:{line_number}"
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{location}: invalid JSON: {error.msg}") from error
            records.append(validate_record(raw, location))
    if not records:
        raise ValueError("no JSONL records found")
    return records


def average(values: list[int]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def summarize_lane(records: list[dict]) -> dict:
    runs = len(records)
    passes = sum(record["outcome"] == "pass" for record in records)
    changed = [record["changed_files"] for record in records if record["changed_files"] is not None]
    diffs = [record["diff_total"] for record in records if record["diff_total"] is not None]
    return {
        "runs": runs,
        "passes": passes,
        "pass_rate_percent": round(100 * passes / runs, 1) if runs else None,
        "average_duration_seconds": average([record["duration_seconds"] for record in records]),
        "average_changed_files": average(changed),
        "average_diff_lines": average(diffs),
    }


def difference(left: float | None, right: float | None) -> float | None:
    return round(left - right, 2) if left is not None and right is not None else None


def build_report(records: list[dict], paths: list[Path]) -> dict:
    grouped = defaultdict(lambda: {"enabled": [], "disabled": []})
    for record in records:
        key = (
            record["agent"],
            record["model"],
            record["cli_version"],
            record["scenario"],
        )
        lane = "enabled" if record["skill_enabled"] else "disabled"
        grouped[key][lane].append(record)

    groups = []
    for key in sorted(grouped, key=lambda item: tuple(value or "" for value in item)):
        agent, model, cli_version, scenario = key
        enabled = summarize_lane(grouped[key]["enabled"])
        disabled = summarize_lane(grouped[key]["disabled"])
        groups.append(
            {
                "agent": agent,
                "model": model,
                "cli_version": cli_version,
                "scenario": scenario,
                "enabled": enabled,
                "disabled": disabled,
                "enabled_minus_disabled": {
                    "pass_rate_percentage_points": difference(
                        enabled["pass_rate_percent"], disabled["pass_rate_percent"]
                    ),
                    "average_changed_files": difference(
                        enabled["average_changed_files"], disabled["average_changed_files"]
                    ),
                    "average_diff_lines": difference(
                        enabled["average_diff_lines"], disabled["average_diff_lines"]
                    ),
                },
            }
        )
    return {
        "schema_version": 1,
        "source_files": [str(path) for path in paths],
        "source_records": len(records),
        "groups": groups,
    }


def require_baseline_number(
    container: dict, key: str, location: str, maximum: float | None = None
) -> float | None:
    if key not in container:
        raise ValueError(f"{location}: missing required field {key}")
    value = container[key]
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{location}: {key} must be null or a nonnegative number")
    if maximum is not None and value > maximum:
        raise ValueError(f"{location}: {key} must not exceed {maximum}")
    return float(value)


def read_baseline(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"{path}: {error.strerror}") from error
    except UnicodeError as error:
        raise ValueError(f"{path}: input must be UTF-8") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{path}: invalid JSON: {error.msg}") from error
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: baseline must be a JSON object")
    if type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
        raise ValueError(f"{path}: unsupported baseline schema_version")
    groups = raw.get("groups")
    if not isinstance(groups, list):
        raise ValueError(f"{path}: baseline groups must be an array")

    indexed = {}
    for index, group in enumerate(groups):
        location = f"{path}:groups[{index}]"
        if not isinstance(group, dict):
            raise ValueError(f"{location}: group must be an object")
        agent = require(group, "agent", str, location)
        scenario = require(group, "scenario", str, location)
        cli_version = require(group, "cli_version", str, location)
        if "model" not in group:
            raise ValueError(f"{location}: missing required field model")
        model = group["model"]
        enabled = group.get("enabled")
        if agent not in {"codex", "claude"} or scenario not in SCENARIOS:
            raise ValueError(f"{location}: unsupported agent or scenario")
        if not cli_version:
            raise ValueError(f"{location}: cli_version must not be empty")
        if model is not None and (not isinstance(model, str) or not model):
            raise ValueError(f"{location}: model must be null or a nonempty string")
        if not isinstance(enabled, dict):
            raise ValueError(f"{location}: enabled must be an object")
        summary = {
            "pass_rate_percent": require_baseline_number(
                enabled, "pass_rate_percent", location, 100
            ),
            "average_duration_seconds": require_baseline_number(
                enabled, "average_duration_seconds", location
            ),
            "average_changed_files": require_baseline_number(
                enabled, "average_changed_files", location
            ),
            "average_diff_lines": require_baseline_number(
                enabled, "average_diff_lines", location
            ),
        }
        key = (agent, scenario)
        if key in indexed:
            raise ValueError(
                f"{path}: baseline has multiple groups for {agent}/{scenario}"
            )
        indexed[key] = {
            "agent": agent,
            "scenario": scenario,
            "model": model,
            "cli_version": cli_version,
            "enabled": summary,
        }
    return indexed


def compare_metric(
    current: float | None,
    baseline: float | None,
    tolerance: float | None,
    lower_is_better: bool,
) -> dict:
    change = difference(current, baseline)
    if tolerance is None or baseline is None:
        regression = False
    elif current is None:
        regression = True
    elif lower_is_better:
        regression = change > tolerance
    else:
        regression = change < -tolerance
    return {
        "baseline": baseline,
        "current": current,
        "change": change,
        "allowed_regression": tolerance,
        "regression": regression,
    }


def add_baseline_comparison(report: dict, path: Path, args: argparse.Namespace) -> int:
    baseline = read_baseline(path)
    thresholds = {
        "pass_rate_percentage_points": args.max_pass_rate_drop,
        "duration_seconds": args.max_duration_increase,
        "changed_files": args.max_files_increase,
        "diff_lines": args.max_diff_increase,
    }
    regression_count = 0
    unmatched_count = 0
    for group in report["groups"]:
        prior = baseline.get((group["agent"], group["scenario"]))
        if prior is None:
            group["baseline_comparison"] = {"status": "unmatched"}
            regression_count += 1
            unmatched_count += 1
            continue
        current = group["enabled"]
        previous = prior["enabled"]
        metrics = {
            "pass_rate_percent": compare_metric(
                current["pass_rate_percent"],
                previous["pass_rate_percent"],
                args.max_pass_rate_drop,
                False,
            ),
            "average_duration_seconds": compare_metric(
                current["average_duration_seconds"],
                previous["average_duration_seconds"],
                args.max_duration_increase,
                True,
            ),
            "average_changed_files": compare_metric(
                current["average_changed_files"],
                previous["average_changed_files"],
                args.max_files_increase,
                True,
            ),
            "average_diff_lines": compare_metric(
                current["average_diff_lines"],
                previous["average_diff_lines"],
                args.max_diff_increase,
                True,
            ),
        }
        regressed = any(metric["regression"] for metric in metrics.values())
        if regressed:
            regression_count += 1
        group["baseline_comparison"] = {
            "status": "regression" if regressed else "pass",
            "baseline_model": prior["model"],
            "baseline_cli_version": prior["cli_version"],
            "metrics": metrics,
        }
    report["baseline"] = {
        "file": str(path),
        "thresholds": thresholds,
        "regression_count": regression_count,
        "unmatched_group_count": unmatched_count,
    }
    return regression_count


def metric(value: float | None, suffix: str = "") -> str:
    return "n/a" if value is None else f"{value:.2f}{suffix}"


def signed_metric(value: float | None, suffix: str = "") -> str:
    return "n/a" if value is None else f"{value:+.2f}{suffix}"


def print_text(report: dict) -> None:
    print(f"Records: {report['source_records']} from {len(report['source_files'])} file(s)")
    for group in report["groups"]:
        model = group["model"] or "unknown-model"
        print(
            f"\n{group['agent']} | {model} | {group['cli_version']} | {group['scenario']}"
        )
        for lane_name in ("enabled", "disabled"):
            lane = group[lane_name]
            print(
                f"  {lane_name:<8} pass={lane['passes']}/{lane['runs']} "
                f"({metric(lane['pass_rate_percent'], '%')}) "
                f"avg_duration={metric(lane['average_duration_seconds'], 's')} "
                f"avg_files={metric(lane['average_changed_files'])} "
                f"avg_diff={metric(lane['average_diff_lines'])}"
            )
        delta = group["enabled_minus_disabled"]
        print(
            "  delta    enabled-disabled: "
            f"pass={metric(delta['pass_rate_percentage_points'], 'pp')} "
            f"files={metric(delta['average_changed_files'])} "
            f"diff={metric(delta['average_diff_lines'])}"
        )
        comparison = group.get("baseline_comparison")
        if comparison is not None:
            if comparison["status"] == "unmatched":
                print("  baseline UNMATCHED: no group for this agent/scenario")
            else:
                metrics = comparison["metrics"]
                print(
                    f"  baseline {comparison['status'].upper()}: "
                    f"pass={signed_metric(metrics['pass_rate_percent']['change'], 'pp')} "
                    f"duration={signed_metric(metrics['average_duration_seconds']['change'], 's')} "
                    f"files={signed_metric(metrics['average_changed_files']['change'])} "
                    f"diff={signed_metric(metrics['average_diff_lines']['change'])}"
                )
    baseline = report.get("baseline")
    if baseline is not None:
        print(
            f"\nBaseline verdict: regressions={baseline['regression_count']} "
            f"unmatched={baseline['unmatched_group_count']}"
        )


def main() -> int:
    args = parse_args()
    try:
        report = build_report(read_records(args.files), args.files)
        regression_count = (
            add_baseline_comparison(report, args.baseline, args)
            if args.baseline is not None
            else 0
        )
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.json:
        json.dump(report, sys.stdout, indent=2)
        print()
    else:
        print_text(report)
    return 1 if args.fail_on_regression and regression_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
