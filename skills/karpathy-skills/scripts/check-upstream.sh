#!/bin/sh

set -eu

raw_base="https://raw.githubusercontent.com/multica-ai/andrej-karpathy-skills"
upstream_path="skills/karpathy-guidelines/SKILL.md"
commits_api="https://api.github.com/repos/multica-ai/andrej-karpathy-skills/commits?path=skills%2Fkarpathy-guidelines%2FSKILL.md&per_page=1"
skill_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
skill_file="$skill_dir/SKILL.md"

usage() {
  printf 'Usage: %s [--prepare] [--remote-revision REVISION]\n' "$0" >&2
  printf 'Exit 0 means current; exit 1 means upstream drift.\n' >&2
}

prepare=0
remote_revision=''
while [ "$#" -gt 0 ]; do
  case "$1" in
    --prepare)
      if [ "$prepare" -eq 1 ]; then
        printf 'Duplicate option: --prepare\n' >&2
        exit 2
      fi
      prepare=1
      shift
      ;;
    --remote-revision)
      if [ -n "$remote_revision" ] || [ "$#" -lt 2 ]; then
        usage
        exit 2
      fi
      remote_revision=$2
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

if [ -z "$remote_revision" ]; then
  remote_revision=$(curl -fsSL "$commits_api" | sed -n 's/^[[:space:]]*"sha": "\([0-9a-f]\{40\}\)",/\1/p' | head -n 1)
fi

pinned_count=$(grep -c '^  upstream-revision: ' "$skill_file" || true)
if [ "$pinned_count" -ne 1 ]; then
  printf 'Expected exactly one upstream-revision in %s\n' "$skill_file" >&2
  exit 2
fi

pinned_revision=$(sed -n 's/^  upstream-revision: //p' "$skill_file")
for revision in "$pinned_revision" "$remote_revision"; do
  if ! printf '%s\n' "$revision" | grep -Eq '^[0-9a-f]{40}$'; then
    printf 'Invalid upstream revision: %s\n' "$revision" >&2
    exit 2
  fi
done

if [ "$pinned_revision" = "$remote_revision" ]; then
  printf 'Karpathy skill is current at %s\n' "$pinned_revision"
  exit 0
fi

temp_dir=$(mktemp -d "${TMPDIR:-/tmp}/karpathy-skills-upstream.XXXXXX")
if [ "$prepare" -eq 0 ]; then
  trap 'rm -rf "$temp_dir"' EXIT HUP INT TERM
fi

pinned_file="$temp_dir/pinned-SKILL.md"
remote_file="$temp_dir/remote-SKILL.md"
patch_file="$temp_dir/upstream.patch"
curl -fsSL "$raw_base/$pinned_revision/$upstream_path" -o "$pinned_file"
curl -fsSL "$raw_base/$remote_revision/$upstream_path" -o "$remote_file"

printf 'Upstream drift: %s -> %s\n' "$pinned_revision" "$remote_revision" >&2
set +e
diff -u \
  --label "upstream/$pinned_revision/$upstream_path" \
  --label "upstream/$remote_revision/$upstream_path" \
  "$pinned_file" "$remote_file" > "$patch_file"
diff_status=$?
set -e

if [ "$diff_status" -gt 1 ]; then
  printf 'Unable to compare upstream skill revisions\n' >&2
  exit 2
fi

cat "$patch_file"
if [ "$diff_status" -eq 0 ]; then
  printf 'The upstream revision changed without changing %s\n' "$upstream_path" >&2
fi

if [ "$prepare" -eq 1 ]; then
  cp "$skill_file" "$temp_dir/local-SKILL.md"
  {
    printf 'Karpathy skill upstream review bundle\n'
    printf 'Pinned revision: %s\n' "$pinned_revision"
    printf 'Candidate revision: %s\n' "$remote_revision"
    printf 'Installed skill: %s\n' "$skill_file"
    printf 'No installed files were modified.\n'
    printf 'Review upstream.patch and preserve the local name, metadata, and autonomy adjustments when applying approved changes.\n'
  } > "$temp_dir/review.txt"
  printf 'Review bundle: %s\n' "$temp_dir" >&2
fi

exit 1
