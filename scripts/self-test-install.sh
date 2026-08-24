#!/bin/sh

set -eu

case "$0" in
  */*) test_source=$0 ;;
  *) test_source=$(command -v "$0") ;;
esac
repository_root=$(CDPATH='' cd -- "$(dirname -- "$test_source")/.." && pwd -P)
installer="$repository_root/scripts/install-cross-agent.sh"
test_root=$(mktemp -d "${TMPDIR:-/tmp}/karpathy-installer-test.XXXXXX")
test_root=$(CDPATH='' cd -- "$test_root" && pwd -P)

cleanup() {
  case "$test_root" in
    "${TMPDIR:-/tmp}"/karpathy-installer-test.*) rm -rf -- "$test_root" ;;
  esac
}
trap cleanup EXIT HUP INT TERM

codex_dir="$test_root/codex-skills"
claude_dir="$test_root/claude-skills"
"$installer" --codex-skills-dir "$codex_dir" --claude-skills-dir "$claude_dir" >/dev/null
diff -qr "$repository_root/skills/karpathy-skills" "$codex_dir/karpathy-skills" >/dev/null
test -L "$claude_dir/karpathy-skills"
test "$(readlink "$claude_dir/karpathy-skills")" = "$codex_dir/karpathy-skills"

set +e
"$installer" --codex-skills-dir "$codex_dir" --claude-skills-dir "$claude_dir" \
  >"$test_root/refuse.out" 2>"$test_root/refuse.err"
command_status=$?
set -e
test "$command_status" -eq 2

"$installer" --replace --codex-skills-dir "$codex_dir" \
  --claude-skills-dir "$claude_dir" >/dev/null
codex_backup=$(find "$codex_dir" -maxdepth 1 \
  -name 'karpathy-skills.backup-*' -type d -print)
test -n "$codex_backup"
diff -qr "$codex_backup" "$codex_dir/karpathy-skills" >/dev/null

conflict_codex="$test_root/conflict-codex"
conflict_claude="$test_root/conflict-claude"
mkdir -p -- "$conflict_codex" "$conflict_claude"
touch "$conflict_claude/karpathy-skills"
set +e
"$installer" --codex-skills-dir "$conflict_codex" \
  --claude-skills-dir "$conflict_claude" \
  >"$test_root/conflict-refuse.out" 2>"$test_root/conflict-refuse.err"
conflict_status=$?
set -e
test "$conflict_status" -eq 2
test ! -e "$conflict_codex/karpathy-skills"

"$installer" --replace --codex-skills-dir "$conflict_codex" \
  --claude-skills-dir "$conflict_claude" >/dev/null
test -L "$conflict_claude/karpathy-skills"
claude_backup_count=$(find "$conflict_claude" -maxdepth 1 \
  -name 'karpathy-skills.backup-*' -type f -print | wc -l | tr -d ' ')
test "$claude_backup_count" -eq 1

printf 'Cross-agent installer self-test passed\n'
