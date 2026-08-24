#!/usr/bin/env python3

import argparse
import json
import math
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


SCENARIOS = {"bugfix", "review", "ambiguity", "scope"}
RUN_NAME = re.compile(
    r"^(?P<stamp>\d{8}T\d{6}Z)-(?P<agent>codex|claude)-"
    r"(?P<scenario>bugfix|review|ambiguity|scope|all)-trials"
    r"(?P<trials>[1-5])-(?P<run_id>\d+)(?P<failed>-failed)?$"
)


def positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer") from error
    if not 1 <= number <= 999:
        raise argparse.ArgumentTypeError("must be between 1 and 999")
    return number


def default_history_dir() -> Path:
    state_home = os.environ.get("XDG_STATE_HOME")
    base = Path(state_home) if state_home else Path.home() / ".local" / "state"
    return base / "karpathy-skills" / "evaluations"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Summarize retained Karpathy skill evaluation runs."
    )
    parser.add_argument("directory", nargs="?", type=Path, default=default_history_dir())
    parser.add_argument("--agent", choices=("codex", "claude"))
    parser.add_argument("--scenario", choices=tuple(sorted(SCENARIOS)))
    parser.add_argument(
        "--limit",
        type=positive_int,
        default=12,
        metavar="N",
        help="show the newest N entries per agent/scenario series (default: 12)",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="emit report as JSON")
    output.add_argument(
        "--markdown", action="store_true", help="emit a Markdown trend dashboard"
    )
    return parser.parse_args()


def load_json(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"{path}: {error.strerror}") from error
    except UnicodeError as error:
        raise ValueError(f"{path}: input must be UTF-8") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{path}: invalid JSON: {error.msg}") from error
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: report must be a JSON object")
    if type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
        raise ValueError(f"{path}: unsupported schema_version")
    if not isinstance(raw.get("groups"), list):
        raise ValueError(f"{path}: groups must be an array")
    return raw


def require_text(container: dict, key: str, location: str) -> str:
    value = container.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{location}: {key} must be a nonempty string")
    return value


def require_metric(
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
        or (maximum is not None and value > maximum)
    ):
        raise ValueError(f"{location}: {key} must be null or a valid metric")
    return float(value)


def require_signed_metric(container: dict, key: str, location: str) -> float | None:
    if key not in container:
        raise ValueError(f"{location}: missing required field {key}")
    value = container[key]
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError(f"{location}: {key} must be null or a finite number")
    return float(value)


def iso_timestamp(stamp: str) -> str:
    parsed = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return parsed.isoformat().replace("+00:00", "Z")


def operational_failure(run_dir: Path, match: re.Match) -> dict:
    log_path = run_dir / "run.log"
    statuses = re.findall(r"^status=(\d+)$", log_path.read_text(encoding="utf-8"), re.M)
    if not statuses:
        raise ValueError(f"{log_path}: failed run is missing its status")
    if int(statuses[-1]) == 0:
        raise ValueError(f"{log_path}: failed run has a successful status")
    return {
        "timestamp": iso_timestamp(match["stamp"]),
        "run_directory": run_dir.name,
        "agent": match["agent"],
        "scenario": match["scenario"],
        "run_scenario": match["scenario"],
        "trials": int(match["trials"]),
        "status": "operational-failure",
        "exit_status": int(statuses[-1]),
        "model": None,
        "cli_version": None,
        "enabled_pass_rate_percent": None,
        "enabled_average_duration_seconds": None,
        "enabled_average_changed_files": None,
        "enabled_average_diff_lines": None,
        "pass_rate_advantage_points": None,
        "changed_files_advantage": None,
        "diff_lines_advantage": None,
    }


def completed_entries(run_dir: Path, match: re.Match) -> list[dict]:
    report_path = run_dir / "report.json"
    if not report_path.is_file():
        raise ValueError(f"{report_path}: completed run is missing its report")
    report = load_json(report_path)
    entries = []
    for index, group in enumerate(report["groups"]):
        location = f"{report_path}:groups[{index}]"
        if not isinstance(group, dict):
            raise ValueError(f"{location}: group must be an object")
        agent = require_text(group, "agent", location)
        scenario = require_text(group, "scenario", location)
        cli_version = require_text(group, "cli_version", location)
        if agent != match["agent"] or scenario not in SCENARIOS:
            raise ValueError(f"{location}: group does not match its run directory")
        if match["scenario"] != "all" and scenario != match["scenario"]:
            raise ValueError(f"{location}: scenario does not match its run directory")
        if "model" not in group:
            raise ValueError(f"{location}: missing required field model")
        model = group["model"]
        if model is not None and (not isinstance(model, str) or not model):
            raise ValueError(f"{location}: model must be null or a nonempty string")
        enabled = group.get("enabled")
        delta = group.get("enabled_minus_disabled")
        if not isinstance(enabled, dict) or not isinstance(delta, dict):
            raise ValueError(f"{location}: enabled and delta summaries are required")
        comparison = group.get("baseline_comparison")
        if comparison is None:
            status = "ungated"
        elif not isinstance(comparison, dict) or comparison.get("status") not in {
            "pass",
            "regression",
            "unmatched",
        }:
            raise ValueError(f"{location}: invalid baseline comparison")
        else:
            status = comparison["status"]
        entries.append(
            {
                "timestamp": iso_timestamp(match["stamp"]),
                "run_directory": run_dir.name,
                "agent": agent,
                "scenario": scenario,
                "run_scenario": match["scenario"],
                "trials": int(match["trials"]),
                "status": status,
                "exit_status": None,
                "model": model,
                "cli_version": cli_version,
                "enabled_pass_rate_percent": require_metric(
                    enabled, "pass_rate_percent", location, 100
                ),
                "enabled_average_duration_seconds": require_metric(
                    enabled, "average_duration_seconds", location
                ),
                "enabled_average_changed_files": require_metric(
                    enabled, "average_changed_files", location
                ),
                "enabled_average_diff_lines": require_metric(
                    enabled, "average_diff_lines", location
                ),
                "pass_rate_advantage_points": require_signed_metric(
                    delta, "pass_rate_percentage_points", location
                ),
                "changed_files_advantage": require_signed_metric(
                    delta, "average_changed_files", location
                ),
                "diff_lines_advantage": require_signed_metric(
                    delta, "average_diff_lines", location
                ),
            }
        )
    if not entries:
        raise ValueError(f"{report_path}: report has no groups")
    return entries


def trend(values: list[float | None]) -> dict:
    measured = [value for value in values if value is not None]
    if not measured:
        return {"first": None, "latest": None, "change": None}
    return {
        "first": measured[0],
        "latest": measured[-1],
        "change": round(measured[-1] - measured[0], 2),
    }


def build_report(directory: Path, agent: str | None, scenario: str | None, limit: int) -> dict:
    if not directory.is_dir():
        raise ValueError(f"{directory}: history directory does not exist")
    entries = []
    runs_scanned = 0
    for run_dir in sorted(directory.iterdir()):
        if not run_dir.is_dir():
            continue
        match = RUN_NAME.fullmatch(run_dir.name)
        if match is None or not (run_dir / "run.log").is_file():
            continue
        runs_scanned += 1
        run_entries = (
            [operational_failure(run_dir, match)]
            if match["failed"]
            else completed_entries(run_dir, match)
        )
        for entry in run_entries:
            if agent is not None and entry["agent"] != agent:
                continue
            if scenario is not None and entry["scenario"] != scenario:
                continue
            entries.append(entry)
    if not entries:
        raise ValueError(f"{directory}: no retained runs matched")

    grouped = defaultdict(list)
    for entry in entries:
        grouped[(entry["agent"], entry["scenario"])].append(entry)
    selected = []
    series = []
    for key in sorted(grouped):
        retained = sorted(
            grouped[key], key=lambda item: (item["timestamp"], item["run_directory"])
        )[-limit:]
        selected.extend(retained)
        agent_name, scenario_name = key
        series.append(
            {
                "agent": agent_name,
                "scenario": scenario_name,
                "entries": len(retained),
                "measured_entries": sum(
                    entry["enabled_pass_rate_percent"] is not None for entry in retained
                ),
                "operational_failures": sum(
                    entry["status"] == "operational-failure" for entry in retained
                ),
                "regressions": sum(
                    entry["status"] in {"regression", "unmatched"} for entry in retained
                ),
                "pass_rate_percent": trend(
                    [entry["enabled_pass_rate_percent"] for entry in retained]
                ),
                "average_changed_files": trend(
                    [entry["enabled_average_changed_files"] for entry in retained]
                ),
                "average_diff_lines": trend(
                    [entry["enabled_average_diff_lines"] for entry in retained]
                ),
                "values": {
                    "pass_rate_percent": [
                        entry["enabled_pass_rate_percent"] for entry in retained
                    ],
                    "average_changed_files": [
                        entry["enabled_average_changed_files"] for entry in retained
                    ],
                    "average_diff_lines": [
                        entry["enabled_average_diff_lines"] for entry in retained
                    ],
                },
                "latest_status": retained[-1]["status"],
                "latest_model": retained[-1]["model"],
                "latest_cli_version": retained[-1]["cli_version"],
            }
        )
    selected.sort(key=lambda item: (item["timestamp"], item["agent"], item["scenario"]))
    return {
        "schema_version": 1,
        "history_directory": str(directory),
        "runs_scanned": runs_scanned,
        "entries_reported": len(selected),
        "limit_per_series": limit,
        "entries": selected,
        "series": series,
    }


def metric(value: float | None, suffix: str = "") -> str:
    return "n/a" if value is None else f"{value:.2f}{suffix}"


def signed(value: float | None, suffix: str = "") -> str:
    return "n/a" if value is None else f"{value:+.2f}{suffix}"


def sparkline(values: list[float | None]) -> str:
    glyphs = "▁▂▃▄▅▆▇█"
    measured = [value for value in values if value is not None]
    if not measured:
        return "·" * len(values)
    low = min(measured)
    high = max(measured)
    if low == high:
        return "".join("·" if value is None else "▄" for value in values)
    return "".join(
        "·"
        if value is None
        else glyphs[round((value - low) * (len(glyphs) - 1) / (high - low))]
        for value in values
    )


def markdown_text(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace("|", "\\|")


def print_text(report: dict) -> None:
    print(
        f"History: {report['history_directory']}\n"
        f"Entries: {report['entries_reported']} from {report['runs_scanned']} run(s)"
    )
    for entry in report["entries"]:
        model = entry["model"] or "unknown-model"
        print(
            f"{entry['timestamp']} {entry['agent']}/{entry['scenario']} "
            f"{entry['status']} {model} "
            f"pass={metric(entry['enabled_pass_rate_percent'], '%')} "
            f"files={metric(entry['enabled_average_changed_files'])} "
            f"diff={metric(entry['enabled_average_diff_lines'])}"
        )
    print("\nTrends (oldest to newest measured entry):")
    for series in report["series"]:
        print(
            f"{series['agent']}/{series['scenario']} runs={series['entries']} "
            f"failures={series['operational_failures']} regressions={series['regressions']} "
            f"pass={signed(series['pass_rate_percent']['change'], 'pp')} "
            f"files={signed(series['average_changed_files']['change'])} "
            f"diff={signed(series['average_diff_lines']['change'])} "
            f"latest={series['latest_status']}"
        )


def print_markdown(report: dict) -> None:
    print("# Karpathy Behavior Evaluation Trends\n")
    print(f"History: `{markdown_text(report['history_directory'])}`  ")
    print(
        f"Entries: {report['entries_reported']} from "
        f"{report['runs_scanned']} retained run(s)\n"
    )
    print("## Summary\n")
    print(
        "| Series | Entries | Failures | Regressions | Pass change | "
        "Files change | Diff change | Latest |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---|")
    for series in report["series"]:
        print(
            f"| {series['agent']}/{series['scenario']} | {series['entries']} | "
            f"{series['operational_failures']} | {series['regressions']} | "
            f"{signed(series['pass_rate_percent']['change'], 'pp')} | "
            f"{signed(series['average_changed_files']['change'])} | "
            f"{signed(series['average_diff_lines']['change'])} | "
            f"{markdown_text(series['latest_status'])} |"
        )

    print("\n## Sparklines\n")
    print("Sparklines run from oldest to newest; `·` means no measurement.\n")
    print("| Series | Pass rate | Changed files | Diff lines |")
    print("|---|---|---|---|")
    for series in report["series"]:
        values = series["values"]
        print(
            f"| {series['agent']}/{series['scenario']} | "
            f"{sparkline(values['pass_rate_percent'])} | "
            f"{sparkline(values['average_changed_files'])} | "
            f"{sparkline(values['average_diff_lines'])} |"
        )

    print("\n## Runs\n")
    print("| Timestamp | Series | Status | Model | Pass | Files | Diff |")
    print("|---|---|---|---|---:|---:|---:|")
    for entry in report["entries"]:
        print(
            f"| {entry['timestamp']} | {entry['agent']}/{entry['scenario']} | "
            f"{markdown_text(entry['status'])} | "
            f"{markdown_text(entry['model'] or 'unknown-model')} | "
            f"{metric(entry['enabled_pass_rate_percent'], '%')} | "
            f"{metric(entry['enabled_average_changed_files'])} | "
            f"{metric(entry['enabled_average_diff_lines'])} |"
        )
def main() -> int:
    args = parse_args()
    try:
        report = build_report(args.directory, args.agent, args.scenario, args.limit)
    except (OSError, UnicodeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.json:
        json.dump(report, sys.stdout, indent=2)
        print()
    elif args.markdown:
        print_markdown(report)
    else:
        print_text(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
