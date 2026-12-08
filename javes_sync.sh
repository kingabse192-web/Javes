#!/usr/bin/env bash
# Javes <-> GitHub two-way sync (runs inside WSL).
#
#   ./javes_sync.sh            one shot: commit every local change, pull, push
#   ./javes_sync.sh "msg"      one shot with a custom commit message
#   ./javes_sync.sh --watch    daemon: sync automatically every 90 seconds
#
# The folder lives on the Windows Desktop (/mnt/c/...), so this script is the
# bridge that keeps the Desktop copy and https://github.com/kingabse192-web/Javes
# identical no matter which side you edit.
set -u
cd "$(dirname "$0")" || exit 1

BR="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"

sync_once() {
  local msg="${1:-auto-sync $(date '+%F %T')}"
  if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
    git add -A || { echo "sync: git add failed"; return 1; }
    git commit -m "$msg" >/dev/null 2>&1 || { echo "sync: commit failed"; return 1; }
    echo "sync: committed '$msg'"
  fi
  # bring in anything pushed from elsewhere first (never auto-resolve conflicts)
  if ! git pull --rebase --autostash origin "$BR" >/dev/null 2>&1; then
    echo "sync: pull/rebase failed (likely a conflict) - resolve manually:"
    echo "       cd \"$(pwd)\" && git status"
    return 1
  fi
  if git push origin "$BR" >/dev/null 2>&1; then
    echo "sync: pushed $(git rev-parse --short HEAD) -> github.com/kingabse192-web/Javes"
  else
    echo "sync: push failed (network?) - will retry next cycle"
    return 1
  fi
  return 0
}

if [ "${1:-}" = "--watch" ]; then
  echo "javes sync watcher started (pid $$, interval 90s, branch $BR)"
  while true; do
    sync_once >/dev/null 2>&1 || true
    sleep 90
  done
else
  sync_once "${1:-}"
fi
