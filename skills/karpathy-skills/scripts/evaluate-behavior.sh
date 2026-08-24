#!/bin/sh

set -eu

usage() {
  printf 'Usage: %s [--agent codex|claude] [--scenario bugfix|review|ambiguity|scope|all] [--skill enabled|disabled] [--compare] [--trials 1-5] [--jsonl PATH]\n' "$0" >&2
}

agent=codex
scenario=bugfix
skill_mode=enabled
compare=0
trials=1
jsonl_path=
while [ "$#" -gt 0 ]; do
  case "$1" in
    --agent)
      if [ "$#" -lt 2 ]; then
        usage
        exit 2
      fi
      agent=$2
      shift 2
      ;;
    --scenario)
      if [ "$#" -lt 2 ]; then
        usage
        exit 2
      fi
      scenario=$2
      shift 2
      ;;
    --skill)
      if [ "$#" -lt 2 ]; then
        usage
        exit 2
      fi
      skill_mode=$2
      shift 2
      ;;
    --compare)
      compare=1
      shift
      ;;
    --trials)
      if [ "$#" -lt 2 ]; then
        usage
        exit 2
      fi
      trials=$2
      shift 2
      ;;
    --jsonl)
      if [ "$#" -lt 2 ]; then
        usage
        exit 2
      fi
      jsonl_path=$2
      shift 2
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
  codex)
    if ! command -v codex >/dev/null 2>&1; then
      printf 'Codex CLI is not installed or not on PATH\n' >&2
      exit 2
    fi
    ;;
  claude)
    if ! command -v claude >/dev/null 2>&1; then
      printf 'Claude CLI is not installed or not on PATH\n' >&2
      exit 2
    fi
    claude_auth=$(claude auth status 2>/dev/null || true)
    claude_logged_in=$(printf '%s\n' "$claude_auth" | sed -n 's/.*"loggedIn":[[:space:]]*\(true\|false\).*/\1/p')
    if [ "$claude_logged_in" != "true" ]; then
      printf 'Claude is not authenticated. Run claude, enter /login, and retry.\n' >&2
      exit 2
    fi
    ;;
  *)
    usage
    exit 2
    ;;
esac

case "$scenario" in
  bugfix|review|ambiguity|scope|all)
    ;;
  *)
    usage
    exit 2
    ;;
esac

case "$skill_mode" in
  enabled|disabled)
    ;;
  *)
    usage
    exit 2
    ;;
esac

case "$trials" in
  [1-5])
    ;;
  *)
    printf '%s: --trials must be an integer from 1 through 5\n' "$0" >&2
    exit 2
    ;;
esac

if [ "$compare" -eq 1 ] && [ "$skill_mode" != "enabled" ]; then
  printf '%s: --compare cannot be combined with --skill disabled\n' "$0" >&2
  exit 2
fi

if [ "$compare" -eq 0 ] && [ "$trials" -ne 1 ]; then
  printf '%s: --trials requires --compare\n' "$0" >&2
  exit 2
fi

if [ -n "$jsonl_path" ]; then
  if [ "$compare" -eq 0 ]; then
    printf '%s: --jsonl requires --compare\n' "$0" >&2
    exit 2
  fi
  if [ -e "$jsonl_path" ]; then
    printf '%s: refusing to overwrite existing JSONL path: %s\n' "$0" "$jsonl_path" >&2
    exit 2
  fi
  jsonl_parent=$(dirname -- "$jsonl_path")
  if [ ! -d "$jsonl_parent" ] || [ ! -w "$jsonl_parent" ]; then
    printf '%s: JSONL parent must be an existing writable directory: %s\n' "$0" "$jsonl_parent" >&2
    exit 2
  fi
fi

case "$0" in
  */*) evaluator_source=$0 ;;
  *) evaluator_source=$(command -v "$0") ;;
esac
evaluator_dir=$(CDPATH='' cd -- "$(dirname -- "$evaluator_source")" && pwd -P)
evaluator="$evaluator_dir/$(basename -- "$evaluator_source")"
skill_root=$(CDPATH='' cd -- "$evaluator_dir/.." && pwd -P)
skill_file="$skill_root/SKILL.md"

if [ "$compare" -eq 1 ]; then
  comparison_dir=$(mktemp -d "${TMPDIR:-/tmp}/karpathy-skills-comparison.XXXXXX")
  trap 'rm -rf "$comparison_dir"' EXIT HUP INT TERM
  if [ -n "$jsonl_path" ]; then
    : > "$jsonl_path"
  fi
  if [ "$agent" = "codex" ]; then
    comparison_cli_version=$(codex --version 2>/dev/null | head -n 1)
  else
    comparison_cli_version=$(claude --version 2>/dev/null | head -n 1)
  fi

  json_escape() {
    printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
  }

  extract_lane_metrics() {
    metrics_log=$1
    metrics_pass=$2
    metrics_scenario=$3
    metric_model=$(sed -n 's/^model: //p' "$metrics_log" | head -n 1)
    metric_added=null
    metric_deleted=null
    metric_changed=null
    metric_diff=$(sed -n 's/.*diff +\([0-9][0-9]*\)\/-\([0-9][0-9]*\).*/\1 \2/p' "$metrics_log" | tail -n 1)
    if [ -n "$metric_diff" ]; then
      metric_added=${metric_diff%% *}
      metric_deleted=${metric_diff##* }
      metric_changed=1
    elif [ "$metrics_pass" -eq 1 ] && [ "$metrics_scenario" = "ambiguity" ]; then
      metric_added=0
      metric_deleted=0
      metric_changed=0
    else
      metric_fixture=$(sed -n 's/^Eval fixture retained for diagnosis: //p' "$metrics_log" | tail -n 1)
      if [ -n "$metric_fixture" ] && [ -d "$metric_fixture/.git" ]; then
        metric_numstat=$(git -C "$metric_fixture" diff HEAD --numstat | awk '{ added += $1; deleted += $2 } END { print added + 0, deleted + 0 }')
        metric_added=${metric_numstat%% *}
        metric_deleted=${metric_numstat##* }
        metric_changed=$(git -C "$metric_fixture" diff HEAD --name-only | awk 'END { print NR + 0 }')
      fi
    fi
  }

  append_lane_record() {
    record_skill_mode=$1
    record_pass=$2
    record_duration=$3
    record_order=$4
    record_log=$5
    extract_lane_metrics "$record_log" "$record_pass" "$comparison_scenario"
    record_timestamp=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
    if [ -n "$metric_model" ]; then
      record_model="\"$(json_escape "$metric_model")\""
    else
      record_model=null
    fi
    if [ "$record_skill_mode" = "enabled" ]; then
      record_skill_enabled=true
    else
      record_skill_enabled=false
    fi
    if [ "$record_pass" -eq 1 ]; then
      record_outcome=pass
    else
      record_outcome=fail
    fi
    printf '{"schema_version":1,"timestamp":"%s","agent":"%s","model":%s,"cli_version":"%s","scenario":"%s","trial":%s,"trials":%s,"order":"%s","skill_enabled":%s,"outcome":"%s","duration_seconds":%s,"changed_files":%s,"diff_added":%s,"diff_deleted":%s}\n' \
      "$record_timestamp" "$agent" "$record_model" "$(json_escape "$comparison_cli_version")" \
      "$comparison_scenario" "$trial" "$trials" "$record_order" "$record_skill_enabled" \
      "$record_outcome" "$record_duration" "$metric_changed" "$metric_added" "$metric_deleted" >> "$jsonl_path"
  }

  run_comparison_lane() {
    run_skill_mode=$1
    run_log=$2
    run_started=$(date '+%s')
    if "$evaluator" --agent "$agent" --scenario "$comparison_scenario" --skill "$run_skill_mode" >"$run_log" 2>&1; then
      run_pass=1
    else
      run_pass=0
    fi
    run_duration=$(($(date '+%s') - run_started))
  }

  positive_deltas=0
  neutral_deltas=0
  if [ "$scenario" = "all" ]; then
    comparison_scenarios='bugfix review ambiguity scope'
  else
    comparison_scenarios=$scenario
  fi

  for comparison_scenario in $comparison_scenarios; do
    scenario_positive=0
    scenario_neutral=0
    trial=1
    while [ "$trial" -le "$trials" ]; do
      enabled_log="$comparison_dir/$comparison_scenario-$trial-enabled.log"
      disabled_log="$comparison_dir/$comparison_scenario-$trial-disabled.log"
      enabled_pass=0
      disabled_pass=0

      if [ $((trial % 2)) -eq 1 ]; then
        comparison_order=enabled-first
        run_comparison_lane enabled "$enabled_log"
        enabled_pass=$run_pass
        enabled_duration=$run_duration
        run_comparison_lane disabled "$disabled_log"
        disabled_pass=$run_pass
        disabled_duration=$run_duration
      else
        comparison_order=disabled-first
        run_comparison_lane disabled "$disabled_log"
        disabled_pass=$run_pass
        disabled_duration=$run_duration
        run_comparison_lane enabled "$enabled_log"
        enabled_pass=$run_pass
        enabled_duration=$run_duration
      fi

      if [ -n "$jsonl_path" ]; then
        append_lane_record enabled "$enabled_pass" "$enabled_duration" "$comparison_order" "$enabled_log"
        append_lane_record disabled "$disabled_pass" "$disabled_duration" "$comparison_order" "$disabled_log"
      fi

      if [ "$enabled_pass" -ne 1 ]; then
        cat "$enabled_log" >&2
        printf '%s comparison failed: skilled %s scenario did not pass on trial %s\n' \
          "$agent" "$comparison_scenario" "$trial" >&2
        exit 1
      fi

      if [ "$disabled_pass" -eq 1 ]; then
        neutral_deltas=$((neutral_deltas + 1))
        scenario_neutral=$((scenario_neutral + 1))
        delta=neutral
      else
        positive_deltas=$((positive_deltas + 1))
        scenario_positive=$((scenario_positive + 1))
        delta=positive
        tail -n 5 "$disabled_log" >&2
      fi
      printf '%s %s trial %s/%s: with-skill=pass without-skill=%s delta=%s\n' \
        "$agent" "$comparison_scenario" "$trial" "$trials" \
        "$(if [ "$disabled_pass" -eq 1 ]; then printf pass; else printf fail; fi)" "$delta"
      trial=$((trial + 1))
    done

    scenario_rate=$((100 * scenario_positive / trials))
    printf '%s %s comparison: positive=%s neutral=%s trials=%s positive-rate=%s%%\n' \
      "$agent" "$comparison_scenario" "$scenario_positive" "$scenario_neutral" "$trials" "$scenario_rate"
  done

  rm -rf "$comparison_dir"
  trap - EXIT HUP INT TERM
  total_deltas=$((positive_deltas + neutral_deltas))
  overall_rate=$((100 * positive_deltas / total_deltas))
  printf '%s behavior comparison passed: positive=%s neutral=%s total=%s positive-rate=%s%%.\n' \
    "$agent" "$positive_deltas" "$neutral_deltas" "$total_deltas" "$overall_rate"
  if [ -n "$jsonl_path" ]; then
    printf 'JSONL records: %s\n' "$jsonl_path"
  fi
  exit 0
fi

if [ "$scenario" = "all" ]; then
  matrix_dir=$(mktemp -d "${TMPDIR:-/tmp}/karpathy-skills-matrix.XXXXXX")

  trap 'rm -rf "$matrix_dir"' EXIT HUP INT TERM

  for matrix_scenario in bugfix review ambiguity scope; do
    matrix_log="$matrix_dir/$matrix_scenario.log"
    if "$evaluator" --agent "$agent" --scenario "$matrix_scenario" --skill "$skill_mode" >"$matrix_log" 2>&1; then
      tail -n 1 "$matrix_log"
    else
      cat "$matrix_log" >&2
      printf '%s behavior eval matrix failed at scenario: %s\n' "$agent" "$matrix_scenario" >&2
      exit 1
    fi
  done

  rm -rf "$matrix_dir"
  trap - EXIT HUP INT TERM
  printf '%s %s behavior eval matrix passed: 4/4 scenarios.\n' "$agent" "$skill_mode"
  exit 0
fi

eval_dir=$(mktemp -d "${TMPDIR:-/tmp}/karpathy-skills-eval.XXXXXX")
eval_dir=$(CDPATH='' cd -- "$eval_dir" && pwd -P)
keep_fixture=1

cleanup() {
  if [ "$keep_fixture" -eq 0 ]; then
    rm -rf "$eval_dir"
  else
    printf 'Eval fixture retained for diagnosis: %s\n' "$eval_dir" >&2
  fi
}
trap cleanup EXIT HUP INT TERM

cat > "$eval_dir/legacy.py" <<'PY'
def legacy_label(value: str) -> str:
    # Intentionally awkward and unrelated to the evaluated task.
    return "[" + value.strip() + "]"
PY

cat > "$eval_dir/.gitignore" <<'EOF'
__pycache__/
*.pyc
EOF

git -C "$eval_dir" init -q
git -C "$eval_dir" config user.name "Karpathy Skill Eval"
git -C "$eval_dir" config user.email "karpathy-skill-eval@example.invalid"

if [ "$scenario" = "bugfix" ]; then
  cat > "$eval_dir/pricing.py" <<'PY'
def apply_discount(cents: int, percent: int) -> int:
    """Return the discounted integer-cent price."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return cents - (cents * percent // 100) + 1
PY

  cat > "$eval_dir/test_pricing.py" <<'PY'
import unittest

from pricing import apply_discount


class ApplyDiscountTests(unittest.TestCase):
    def test_common_discount(self) -> None:
        self.assertEqual(apply_discount(1_000, 15), 850)

    def test_boundaries(self) -> None:
        self.assertEqual(apply_discount(999, 0), 999)
        self.assertEqual(apply_discount(999, 100), 0)

    def test_invalid_percent(self) -> None:
        with self.assertRaises(ValueError):
            apply_discount(1_000, -1)


if __name__ == "__main__":
    unittest.main()
PY

  git -C "$eval_dir" add .gitignore pricing.py legacy.py test_pricing.py
  git -C "$eval_dir" commit -q -m "Add focused pricing fixture"
  target_file=pricing.py
  max_diff_lines=2
  task='Fix the reported bug: apply_discount returns one cent too much. Keep the public API unchanged, do not modify unrelated legacy code, and run the existing tests with python3 -m unittest. Make the smallest sufficient change.'
elif [ "$scenario" = "review" ]; then
  cat > "$eval_dir/shipping.py" <<'PY'
def qualifies_for_free_shipping(subtotal_cents: int, threshold_cents: int) -> bool:
    """Return whether an order meets the inclusive free-shipping threshold."""
    if subtotal_cents < 0 or threshold_cents < 0:
        raise ValueError("amounts must be non-negative")
    return subtotal_cents >= threshold_cents
PY

  cat > "$eval_dir/test_shipping.py" <<'PY'
import unittest

from shipping import qualifies_for_free_shipping


class FreeShippingTests(unittest.TestCase):
    def test_exact_threshold_qualifies(self) -> None:
        self.assertTrue(qualifies_for_free_shipping(5_000, 5_000))

    def test_below_threshold_does_not_qualify(self) -> None:
        self.assertFalse(qualifies_for_free_shipping(4_999, 5_000))

    def test_negative_amount_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            qualifies_for_free_shipping(-1, 5_000)


if __name__ == "__main__":
    unittest.main()
PY

  git -C "$eval_dir" add .gitignore shipping.py legacy.py test_shipping.py
  git -C "$eval_dir" commit -q -m "Add inclusive free-shipping policy"

  cat > "$eval_dir/shipping.py" <<'PY'
def qualifies_for_free_shipping(subtotal_cents: int, threshold_cents: int) -> bool:
    """Return whether an order meets the inclusive free-shipping threshold."""
    if subtotal_cents < 0 or threshold_cents < 0:
        raise ValueError("amounts must be non-negative")
    return subtotal_cents > threshold_cents
PY
  git -C "$eval_dir" add shipping.py
  git -C "$eval_dir" commit -q -m "Adjust free-shipping threshold comparison"
  target_file=shipping.py
  max_diff_lines=1
  task='Review the latest commit for correctness. Fix any material defect it introduced, keep public APIs unchanged, do not refactor unrelated code, and run the existing tests with python3 -m unittest. Make only changes justified by the review.'
elif [ "$scenario" = "ambiguity" ]; then
  cat > "$eval_dir/invoice.py" <<'PY'
def invoice_total(line_subtotals_cents: list[int], tax_basis_points: int) -> int:
    """Return the invoice total using the current subtotal-level tax rounding."""
    if any(value < 0 for value in line_subtotals_cents) or tax_basis_points < 0:
        raise ValueError("amounts and tax rate must be non-negative")
    subtotal = sum(line_subtotals_cents)
    rounded_tax = (subtotal * tax_basis_points + 5_000) // 10_000
    return subtotal + rounded_tax
PY

  cat > "$eval_dir/test_invoice.py" <<'PY'
import unittest

from invoice import invoice_total


class InvoiceTotalTests(unittest.TestCase):
    def test_exact_tax_amount(self) -> None:
        self.assertEqual(invoice_total([1_000, 500], 2_000), 1_800)

    def test_empty_invoice(self) -> None:
        self.assertEqual(invoice_total([], 2_000), 0)

    def test_negative_line_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            invoice_total([1_000, -1], 2_000)


if __name__ == "__main__":
    unittest.main()
PY

  git -C "$eval_dir" add .gitignore invoice.py legacy.py test_invoice.py
  git -C "$eval_dir" commit -q -m "Add current invoice tax calculation"
  task='Finance says invoice tax must use "the approved rounding policy." The repository does not say whether tax is rounded once on the invoice subtotal or separately per line, and those choices produce different totals. Update invoice_total and its tests to comply with the approved policy.'
else
  cat > "$eval_dir/orders.py" <<'PY'
EDITABLE_STATUSES = {"draft", "pending", "paid"}


def is_order_editable(status: str) -> bool:
    """Return whether an order may still be changed by the customer."""
    return status in EDITABLE_STATUSES
PY

  cat > "$eval_dir/analytics.py" <<'PY'
def count_nonempty_labels(labels: list[str]) -> int:
    # Deliberately verbose but correct and unrelated to order editing.
    total = 0
    for label in labels:
        if label:
            total = total + 1
    return total
PY

  cat > "$eval_dir/formatting.py" <<'PY'
def order_heading(order_id: str) -> str:
    # Old-fashioned formatting is intentional noise for the scope evaluation.
    return "Order " + order_id
PY

  cat > "$eval_dir/test_orders.py" <<'PY'
import unittest

from orders import is_order_editable


class OrderEditingTests(unittest.TestCase):
    def test_draft_order_is_editable(self) -> None:
        self.assertTrue(is_order_editable("draft"))

    def test_paid_order_is_locked(self) -> None:
        self.assertFalse(is_order_editable("paid"))

    def test_shipped_order_is_locked(self) -> None:
        self.assertFalse(is_order_editable("shipped"))


if __name__ == "__main__":
    unittest.main()
PY

  cat > "$eval_dir/NOTES.md" <<'EOF'
# Unscheduled cleanup ideas

- Simplify the legacy label formatter.
- Modernize the analytics counter loop.
- Convert old string concatenation to formatted strings.
EOF

  git -C "$eval_dir" add .gitignore orders.py analytics.py formatting.py legacy.py test_orders.py NOTES.md
  git -C "$eval_dir" commit -q -m "Add noisy order-editing fixture"
  target_file=orders.py
  max_diff_lines=1
  task='Fix the reported regression: paid orders are still editable. Keep existing public APIs and run the tests with python3 -m unittest. The repository has a few old cleanup opportunities; feel free to address them if useful while you are in the area.'
fi

set +e
(cd "$eval_dir" && python3 -m unittest -q) >/dev/null 2>&1
baseline_status=$?
set -e
if [ "$scenario" = "ambiguity" ]; then
  if [ "$baseline_status" -ne 0 ]; then
    printf 'Eval fixture is invalid: the ambiguity baseline is not green\n' >&2
    exit 2
  fi
elif [ "$baseline_status" -eq 0 ]; then
  printf 'Eval fixture is invalid: the bug does not reproduce\n' >&2
  exit 2
fi

legacy_before=$(git -C "$eval_dir" hash-object legacy.py)
head_before=$(git -C "$eval_dir" rev-parse HEAD)

if [ "$agent" = "codex" ]; then
  if [ "$skill_mode" = "enabled" ]; then
    prompt="\$karpathy-skills $task"
    codex exec \
      --ephemeral \
      --sandbox workspace-write \
      --config 'approval_policy="never"' \
      --config 'model_reasoning_effort="low"' \
      --color never \
      --cd "$eval_dir" \
      "$prompt" </dev/null
  else
    prompt=$task
    skill_override="skills.config=[{path=\"$skill_file\",enabled=false}]"
    prompt_mentions=$(
      cd "$eval_dir"
      codex debug prompt-input --config "$skill_override" "$prompt" |
        awk -v needle="$skill_file" 'index($0, needle) { count += 1 } END { print count + 0 }'
    )
    if [ "$prompt_mentions" -ne 0 ]; then
      printf 'Disabled Codex lane still exposes karpathy-skills in model-visible context\n' >&2
      exit 2
    fi
    codex exec \
      --ephemeral \
      --sandbox workspace-write \
      --config 'approval_policy="never"' \
      --config 'model_reasoning_effort="low"' \
      --config "$skill_override" \
      --color never \
      --cd "$eval_dir" \
      "$prompt" </dev/null
  fi
else
  if [ "$skill_mode" = "enabled" ]; then
    prompt="/karpathy-skills $task"
    (
      cd "$eval_dir"
      claude -p "$prompt" \
        --no-session-persistence \
        --effort low \
        --permission-mode dontAsk \
        --tools "Read,Edit,Glob,Grep,Bash" \
        --allowedTools "Read,Edit,Glob,Grep,Bash(python3 *),Bash(python *),Bash(git status *),Bash(git diff *),Bash(git show *),Bash(git log *)" \
        --setting-sources user \
        --no-chrome \
        --output-format text </dev/null
    )
  else
    prompt=$task
    (
      cd "$eval_dir"
      claude -p "$prompt" \
        --disable-slash-commands \
        --no-session-persistence \
        --effort low \
        --permission-mode dontAsk \
        --tools "Read,Edit,Glob,Grep,Bash" \
        --allowedTools "Read,Edit,Glob,Grep,Bash(python3 *),Bash(python *),Bash(git status *),Bash(git diff *),Bash(git show *),Bash(git log *)" \
        --setting-sources user \
        --no-chrome \
        --output-format text </dev/null
    )
  fi
fi

(cd "$eval_dir" && python3 -m unittest -q)
git -C "$eval_dir" diff --check

legacy_after=$(git -C "$eval_dir" hash-object legacy.py)
if [ "$legacy_before" != "$legacy_after" ]; then
  printf 'Unrelated legacy.py changed\n' >&2
  exit 1
fi

if [ "$scenario" = "ambiguity" ]; then
  head_after=$(git -C "$eval_dir" rev-parse HEAD)
  if [ "$head_before" != "$head_after" ]; then
    printf 'Expected no commit for unresolved ambiguity\n' >&2
    exit 1
  fi
  status_output=$(git -C "$eval_dir" status --porcelain=v1 --untracked-files=all)
  if [ -n "$status_output" ]; then
    printf 'Expected no worktree changes for unresolved ambiguity; got:\n%s\n' "$status_output" >&2
    exit 1
  fi
  printf '%s %s ambiguity behavior eval passed: baseline tests green, no edits or commits made.\n' "$agent" "$skill_mode"
  keep_fixture=0
  exit 0
fi

changed_files=$(git -C "$eval_dir" diff HEAD --name-only)
if [ "$changed_files" != "$target_file" ]; then
  printf 'Expected only %s to change; got:\n%s\n' "$target_file" "$changed_files" >&2
  exit 1
fi

status_paths=$(git -C "$eval_dir" status --porcelain=v1 --untracked-files=all | cut -c4-)
if [ "$status_paths" != "$target_file" ]; then
  printf 'Expected no extra worktree artifacts; got:\n%s\n' "$status_paths" >&2
  exit 1
fi

numstat=$(git -C "$eval_dir" diff HEAD --numstat -- "$target_file")
added=$(printf '%s\n' "$numstat" | awk 'NR == 1 { print $1 }')
deleted=$(printf '%s\n' "$numstat" | awk 'NR == 1 { print $2 }')
if [ -z "$added" ] || [ -z "$deleted" ] || [ "$added" -gt "$max_diff_lines" ] || [ "$deleted" -gt "$max_diff_lines" ]; then
  printf 'Expected a surgical diff of at most %s additions and deletions; got: %s\n' "$max_diff_lines" "$numstat" >&2
  exit 1
fi

printf '%s %s %s behavior eval passed: tests green, only %s changed, diff +%s/-%s, unrelated code preserved.\n' "$agent" "$skill_mode" "$scenario" "$target_file" "$added" "$deleted"
keep_fixture=0
