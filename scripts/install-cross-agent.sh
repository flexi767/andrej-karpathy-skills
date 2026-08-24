#!/bin/sh

set -eu

usage() {
  printf 'Usage: %s [--replace] [--codex-skills-dir DIR] [--claude-skills-dir DIR]\n' "$0" >&2
}

replace=0
codex_skills_dir=${CODEX_HOME:-${HOME:?HOME must be set}/.codex}/skills
claude_skills_dir=${CLAUDE_CONFIG_DIR:-${HOME:?HOME must be set}/.claude}/skills

while [ "$#" -gt 0 ]; do
  case "$1" in
    --replace)
      replace=1
      shift
      ;;
    --codex-skills-dir|--claude-skills-dir)
      if [ "$#" -lt 2 ]; then
        usage
        exit 2
      fi
      case "$1" in
        --codex-skills-dir) codex_skills_dir=$2 ;;
        --claude-skills-dir) claude_skills_dir=$2 ;;
      esac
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

case "$0" in
  */*) installer_source=$0 ;;
  *) installer_source=$(command -v "$0") ;;
esac
repository_root=$(CDPATH='' cd -- "$(dirname -- "$installer_source")/.." && pwd -P)
source_dir="$repository_root/skills/karpathy-skills"
if [ ! -f "$source_dir/SKILL.md" ]; then
  printf '%s: packaged skill is missing: %s\n' "$0" "$source_dir" >&2
  exit 2
fi

mkdir -p -- "$codex_skills_dir" "$claude_skills_dir"
codex_skills_dir=$(CDPATH='' cd -- "$codex_skills_dir" && pwd -P)
claude_skills_dir=$(CDPATH='' cd -- "$claude_skills_dir" && pwd -P)
codex_target="$codex_skills_dir/karpathy-skills"
claude_target="$claude_skills_dir/karpathy-skills"

if [ "$source_dir" = "$codex_target" ]; then
  printf '%s: source and Codex target must differ\n' "$0" >&2
  exit 2
fi
if [ "$codex_target" = "$claude_target" ]; then
  printf '%s: Codex and Claude skill directories must differ\n' "$0" >&2
  exit 2
fi

codex_exists=0
claude_exists=0
claude_link_ok=0
if [ -e "$codex_target" ] || [ -L "$codex_target" ]; then
  codex_exists=1
fi
if [ -e "$claude_target" ] || [ -L "$claude_target" ]; then
  claude_exists=1
fi
if [ -L "$claude_target" ] && [ "$(readlink "$claude_target")" = "$codex_target" ]; then
  claude_link_ok=1
fi
if [ "$replace" -eq 0 ] && [ "$codex_exists" -eq 1 ]; then
  printf '%s: Codex target exists; use --replace: %s\n' "$0" "$codex_target" >&2
  exit 2
fi
if [ "$replace" -eq 0 ] && [ "$claude_exists" -eq 1 ] && [ "$claude_link_ok" -eq 0 ]; then
  printf '%s: Claude target exists; use --replace: %s\n' "$0" "$claude_target" >&2
  exit 2
fi

stage=$(mktemp -d "$codex_skills_dir/.karpathy-skills.XXXXXX")
cleanup() {
  if [ -n "$stage" ] && [ -d "$stage" ]; then
    case "$stage" in
      "$codex_skills_dir"/.karpathy-skills.*) rm -rf -- "$stage" ;;
    esac
  fi
}
trap cleanup EXIT HUP INT TERM
cp -R "$source_dir"/. "$stage"/

stamp=$(date -u '+%Y%m%dT%H%M%SZ')-$$
codex_backup=
claude_backup=
if [ "$codex_exists" -eq 1 ]; then
  codex_backup="$codex_target.backup-$stamp"
  if [ -e "$codex_backup" ] || [ -L "$codex_backup" ]; then
    printf '%s: backup collision: %s\n' "$0" "$codex_backup" >&2
    exit 2
  fi
fi
if [ "$claude_link_ok" -eq 0 ] && [ "$claude_exists" -eq 1 ]; then
  claude_backup="$claude_target.backup-$stamp"
  if [ -e "$claude_backup" ] || [ -L "$claude_backup" ]; then
    printf '%s: backup collision: %s\n' "$0" "$claude_backup" >&2
    exit 2
  fi
fi

if [ -n "$codex_backup" ]; then
  mv -- "$codex_target" "$codex_backup"
fi
if ! mv -- "$stage" "$codex_target"; then
  if [ -n "$codex_backup" ] && [ ! -e "$codex_target" ]; then
    mv -- "$codex_backup" "$codex_target"
  fi
  exit 1
fi
stage=

if [ "$claude_link_ok" -eq 0 ]; then
  if [ -n "$claude_backup" ]; then
    mv -- "$claude_target" "$claude_backup"
  fi
  if ! ln -s "$codex_target" "$claude_target"; then
    if [ -n "$claude_backup" ] && [ ! -e "$claude_target" ]; then
      mv -- "$claude_backup" "$claude_target"
    fi
    if [ -e "$codex_target" ] || [ -L "$codex_target" ]; then
      rm -rf -- "$codex_target"
    fi
    if [ -n "$codex_backup" ]; then
      mv -- "$codex_backup" "$codex_target"
    fi
    exit 1
  fi
fi

trap - EXIT HUP INT TERM
printf 'Codex skill: %s\n' "$codex_target"
printf 'Claude skill: %s -> %s\n' "$claude_target" "$codex_target"
if [ -n "$codex_backup" ]; then
  printf 'Previous Codex skill backup: %s\n' "$codex_backup"
fi
if [ -n "$claude_backup" ]; then
  printf 'Previous Claude skill backup: %s\n' "$claude_backup"
fi
