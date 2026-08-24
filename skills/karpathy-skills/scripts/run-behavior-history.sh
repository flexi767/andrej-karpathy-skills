#!/bin/sh

set -eu

usage() {
  printf 'Usage: %s [--agent codex|claude] [--scenario bugfix|review|ambiguity|scope|all] [--trials 1-5] [--output-dir DIR] [--keep 1-999] [--baseline FILE] [--fail-on-regression] [--max-pass-rate-drop POINTS] [--max-duration-increase SECONDS] [--max-files-increase COUNT] [--max-diff-increase LINES]\n' "$0" >&2
}

validate_nonnegative_number() {
  value=$1
  option=$2
  if ! awk -v number="$value" 'BEGIN {
    if (number ~ /^([0-9]+([.][0-9]*)?|[.][0-9]+)$/) exit 0
    exit 1
  }'; then
    printf '%s: %s must be a nonnegative number\n' "$0" "$option" >&2
    exit 2
  fi
}

agent=codex
scenario=scope
trials=3
output_dir=${XDG_STATE_HOME:-${HOME:?HOME must be set}/.local/state}/karpathy-skills/evaluations
keep=
baseline=
fail_on_regression=0
max_pass_rate_drop=0
max_duration_increase=
max_files_increase=0
max_diff_increase=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --agent|--scenario|--trials|--output-dir|--keep|--baseline|--max-pass-rate-drop|--max-duration-increase|--max-files-increase|--max-diff-increase)
      if [ "$#" -lt 2 ]; then
        usage
        exit 2
      fi
      case "$1" in
        --agent) agent=$2 ;;
        --scenario) scenario=$2 ;;
        --trials) trials=$2 ;;
        --output-dir) output_dir=$2 ;;
        --keep) keep=$2 ;;
        --baseline) baseline=$2 ;;
        --max-pass-rate-drop) max_pass_rate_drop=$2 ;;
        --max-duration-increase) max_duration_increase=$2 ;;
        --max-files-increase) max_files_increase=$2 ;;
        --max-diff-increase) max_diff_increase=$2 ;;
      esac
      shift 2
      ;;
    --fail-on-regression)
      fail_on_regression=1
      shift
      ;;
    --help)
      usage
      exit 0
      ;;
    *)
      usage
      exit 2
      ;;
  esac
done

case "$agent" in
  codex|claude) ;;
  *) usage; exit 2 ;;
esac
case "$scenario" in
  bugfix|review|ambiguity|scope|all) ;;
  *) usage; exit 2 ;;
esac
case "$trials" in
  [1-5]) ;;
  *) printf '%s: --trials must be an integer from 1 through 5\n' "$0" >&2; exit 2 ;;
esac
case "$keep" in
  ''|[1-9]|[1-9][0-9]|[1-9][0-9][0-9]) ;;
  *) printf '%s: --keep must be an integer from 1 through 999\n' "$0" >&2; exit 2 ;;
esac

if [ -z "$baseline" ]; then
  if [ "$fail_on_regression" -eq 1 ] || [ "$max_pass_rate_drop" != 0 ] || \
    [ -n "$max_duration_increase" ] || [ "$max_files_increase" != 0 ] || \
    [ "$max_diff_increase" != 0 ]; then
    printf '%s: regression options require --baseline\n' "$0" >&2
    exit 2
  fi
elif [ ! -f "$baseline" ] || [ ! -r "$baseline" ]; then
  printf '%s: baseline must be a readable file: %s\n' "$0" "$baseline" >&2
  exit 2
fi
validate_nonnegative_number "$max_pass_rate_drop" --max-pass-rate-drop
validate_nonnegative_number "$max_files_increase" --max-files-increase
validate_nonnegative_number "$max_diff_increase" --max-diff-increase
if [ -n "$max_duration_increase" ]; then
  validate_nonnegative_number "$max_duration_increase" --max-duration-increase
fi
if [ -n "$baseline" ]; then
  baseline_dir=$(CDPATH='' cd -- "$(dirname -- "$baseline")" && pwd -P)
  baseline="$baseline_dir/$(basename -- "$baseline")"
fi

case "$0" in
  */*) runner_source=$0 ;;
  *) runner_source=$(command -v "$0") ;;
esac
scripts_dir=$(CDPATH='' cd -- "$(dirname -- "$runner_source")" && pwd -P)
evaluator="$scripts_dir/evaluate-behavior.sh"
reporter="$scripts_dir/report-behavior.py"

mkdir -p -- "$output_dir"
output_dir=$(CDPATH='' cd -- "$output_dir" && pwd -P)
timestamp=$(date -u '+%Y%m%dT%H%M%SZ')
run_name="$timestamp-$agent-$scenario-trials$trials-$$"
completed_dir="$output_dir/$run_name"
failed_dir="$output_dir/$run_name-failed"
if [ -e "$completed_dir" ] || [ -e "$failed_dir" ]; then
  printf '%s: refusing run-directory collision: %s\n' "$0" "$run_name" >&2
  exit 2
fi

prune_history() {
  preserve=$1
  if [ -z "$keep" ]; then
    return 0
  fi
  keep_older=$((keep - 1))
  history_pattern="????????T??????Z-$agent-$scenario-trials[1-5]-*"
  find "$output_dir" -mindepth 1 -maxdepth 1 -type d \
    -name "$history_pattern" ! -path "$preserve" -print | \
    LC_ALL=C sort -r | awk -v retain="$keep_older" 'NR > retain' | \
    while IFS= read -r old_run; do
      case "$old_run" in
        "$output_dir"/????????T??????Z-"$agent"-"$scenario"-trials[1-5]-*) ;;
        *)
          printf 'Skipped unsafe prune candidate: %s\n' "$old_run" >> "$preserve/run.log"
          continue
          ;;
      esac
      if [ ! -f "$old_run/run.log" ]; then
        printf 'Skipped run without log: %s\n' "$old_run" >> "$preserve/run.log"
        continue
      fi
      rm -rf -- "$old_run"
      printf 'Pruned old run: %s\n' "$(basename -- "$old_run")" >> "$preserve/run.log"
    done
}

staging_dir=$(mktemp -d "$output_dir/.karpathy-run.XXXXXX")
results_file="$staging_dir/results.jsonl"
report_file="$staging_dir/report.json"
log_file="$staging_dir/run.log"

# shellcheck disable=SC2317,SC2329 # Invoked through trap.
cleanup() {
  status=$?
  if [ -d "$staging_dir" ]; then
    if [ -f "$results_file" ]; then
      mv "$results_file" "$staging_dir/results.partial.jsonl"
    fi
    if [ -f "$report_file" ]; then
      mv "$report_file" "$staging_dir/report.partial.json"
    fi
    printf 'status=%s\n' "$status" >> "$log_file"
    mv "$staging_dir" "$failed_dir"
    prune_history "$failed_dir"
    printf 'Failed run artifacts: %s\n' "$failed_dir" >&2
  fi
  return "$status"
}
trap cleanup EXIT HUP INT TERM

printf 'Starting %s %s comparison (%s trial(s))\n' "$agent" "$scenario" "$trials"
if (CDPATH='' cd -- "$staging_dir" && \
  "$evaluator" --agent "$agent" --scenario "$scenario" --compare \
    --trials "$trials" --jsonl results.jsonl) > "$log_file" 2>&1; then
  evaluation_status=0
else
  evaluation_status=$?
fi
retained_fixtures=$(sed -n 's/^Eval fixture retained for diagnosis: //p' "$log_file")
temp_root=$(CDPATH='' cd -- "${TMPDIR:-/tmp}" && pwd -P)
printf '%s\n' "$retained_fixtures" | while IFS= read -r fixture; do
  if [ -z "$fixture" ] || [ ! -d "$fixture/.git" ]; then
    continue
  fi
  fixture=$(CDPATH='' cd -- "$fixture" && pwd -P)
  case "$fixture" in
    "$temp_root"/karpathy-skills-eval.*) ;;
    *)
      printf 'Ignored unsafe retained fixture path: %s\n' "$fixture" >> "$log_file"
      continue
      ;;
  esac
  fixture_name=$(basename -- "$fixture")
  mkdir -p -- "$staging_dir/fixtures"
  if [ -e "$staging_dir/fixtures/$fixture_name" ]; then
    printf 'Duplicate retained fixture name: %s\n' "$fixture_name" >&2
    exit 2
  fi
  mv "$fixture" "$staging_dir/fixtures/$fixture_name"
  printf 'Archived eval fixture: fixtures/%s\n' "$fixture_name" >> "$log_file"
done
if [ "$evaluation_status" -ne 0 ]; then
  tail -n 10 "$log_file" >&2
  exit "$evaluation_status"
fi

set -- --json
if [ -n "$baseline" ]; then
  set -- "$@" --baseline "$baseline" \
    --max-pass-rate-drop "$max_pass_rate_drop" \
    --max-files-increase "$max_files_increase" \
    --max-diff-increase "$max_diff_increase"
  if [ -n "$max_duration_increase" ]; then
    set -- "$@" --max-duration-increase "$max_duration_increase"
  fi
  if [ "$fail_on_regression" -eq 1 ]; then
    set -- "$@" --fail-on-regression
  fi
fi

if (CDPATH='' cd -- "$staging_dir" && \
  "$reporter" "$@" results.jsonl) > "$report_file" 2>> "$log_file"; then
  report_status=0
else
  report_status=$?
fi
if [ "$report_status" -gt 1 ]; then
  tail -n 10 "$log_file" >&2
  exit "$report_status"
fi

mv "$staging_dir" "$completed_dir"
prune_history "$completed_dir"
trap - EXIT HUP INT TERM
printf 'Run artifacts: %s\n' "$completed_dir"
printf 'Evaluation log: %s/run.log\n' "$completed_dir"
printf 'JSONL records: %s/results.jsonl\n' "$completed_dir"
printf 'Aggregate report: %s/report.json\n' "$completed_dir"
if [ "$report_status" -eq 1 ]; then
  printf 'Baseline verdict: regression\n' >&2
fi
exit "$report_status"
