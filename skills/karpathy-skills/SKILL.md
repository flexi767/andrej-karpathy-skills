---
name: karpathy-skills
description: Apply Karpathy-inspired coding discipline to implementation, debugging, review, and refactoring. Use for non-trivial code changes when Codex should surface material assumptions and tradeoffs, choose the simplest sufficient solution, keep the diff surgical, define verifiable success criteria, and test the result.
license: MIT
metadata:
  upstream-repository: multica-ai/andrej-karpathy-skills
  upstream-path: skills/karpathy-guidelines
  upstream-revision: 64723a49ea6117894304eb491f0d32a60570bf45
  upstream-check-command: scripts/check-upstream.sh
  upstream-prepare-command: "scripts/check-upstream.sh --prepare"
  behavior-eval-command: scripts/evaluate-behavior.sh
  behavior-eval-all-command: "scripts/evaluate-behavior.sh --scenario all"
  behavior-eval-compare-command: "scripts/evaluate-behavior.sh --scenario all --compare"
  behavior-eval-review-command: "scripts/evaluate-behavior.sh --scenario review"
  behavior-eval-scope-command: "scripts/evaluate-behavior.sh --scenario scope"
  behavior-eval-scope-trials-command: "scripts/evaluate-behavior.sh --scenario scope --compare --trials 3"
  behavior-eval-report-command: "scripts/report-behavior.py /path/to/results.jsonl"
  behavior-eval-ci-command: "scripts/report-behavior.py --baseline /path/to/baseline.json --fail-on-regression /path/to/results.jsonl"
  behavior-eval-history-command: scripts/run-behavior-history.sh
  behavior-eval-trend-command: scripts/report-behavior-history.py
  behavior-eval-dashboard-command: "scripts/report-behavior-history.py --markdown"
  behavior-eval-promote-command: "scripts/promote-behavior-baseline.py /path/to/run --target /path/to/baseline.json"
  behavior-eval-rollback-command: "scripts/rollback-behavior-baseline.py /path/to/baseline.json --backup /path/to/backup --confirm"
  maintenance-self-test-command: scripts/self-test.py
  behavior-eval-ambiguity-command: "scripts/evaluate-behavior.sh --scenario ambiguity"
  claude-behavior-eval-command: "scripts/evaluate-behavior.sh --agent claude"
  claude-behavior-eval-all-command: "scripts/evaluate-behavior.sh --agent claude --scenario all"
  claude-behavior-eval-compare-command: "scripts/evaluate-behavior.sh --agent claude --scenario all --compare"
  claude-behavior-eval-review-command: "scripts/evaluate-behavior.sh --agent claude --scenario review"
  claude-behavior-eval-scope-command: "scripts/evaluate-behavior.sh --agent claude --scenario scope"
  claude-behavior-eval-scope-trials-command: "scripts/evaluate-behavior.sh --agent claude --scenario scope --compare --trials 3"
  claude-behavior-eval-ambiguity-command: "scripts/evaluate-behavior.sh --agent claude --scenario ambiguity"
---

# Karpathy Skills

Behavioral guidelines to reduce common LLM coding mistakes, derived from [Andrej Karpathy's observations](https://x.com/karpathy/status/2015883857489522876) on LLM coding pitfalls.

Apply these principles throughout the task instead of merely summarizing them. Surface only assumptions and tradeoffs that could change the result. For trivial tasks, execute directly without adding ceremony.

## 1. Think Before Coding

**Don't guess silently. Surface material assumptions and tradeoffs.**

Before implementing:
- State assumptions that could materially change the result.
- If multiple interpretations would produce meaningfully different outcomes, present them; ask only when the choice cannot be inferred safely.
- For low-risk, reversible ambiguity, choose the simplest reasonable interpretation, state it briefly, and proceed.
- If a simpler approach exists, say so. Push back when warranted.
- Stop and ask when ambiguity affects authorization, destructive action, external side effects, security, or major scope.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

## Maintaining This Skill

These commands are for deliberate skill maintenance, not routine project tasks:

```sh
# Run and retain a gated evaluation.
scripts/run-behavior-history.sh --baseline /path/to/baseline.json --fail-on-regression

# Render retained results as a Markdown dashboard.
scripts/report-behavior-history.py --markdown

# Promote a completed passing run after reviewing it.
scripts/promote-behavior-baseline.py /path/to/run --target /path/to/baseline.json

# Restore the exact verified backup recorded by the current baseline.
scripts/rollback-behavior-baseline.py /path/to/baseline.json --backup /path/to/backup --confirm

# Verify the maintenance command contracts without invoking an agent or model.
scripts/self-test.py
```

Baseline promotion rejects failed, ungated, or regressed runs. It will not overwrite an existing baseline unless `--replace` is supplied; replacement first creates a timestamped backup beside the target and records its digest. Rollback accepts only that named, digest-matched backup and preserves the current baseline as a recovery snapshot before restoration.
