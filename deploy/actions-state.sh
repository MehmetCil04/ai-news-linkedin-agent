#!/usr/bin/env bash
# actions-state.sh — keeps the agent's SQLite state between GitHub Actions runs.
#
# The database holds unpublished drafts, so it is never stored in plain text: it is encrypted with
# gpg (AES256, passphrase from $STATE_PASSPHRASE) and committed to an orphan branch (default
# "agent-state", one commit per run, so an earlier state can be restored from the branch history).
#
#   actions-state.sh pull DATA_DIR   restore DATA_DIR/agent.db (first run: start empty)
#   actions-state.sh push DATA_DIR   encrypt DATA_DIR/agent.db and commit it to the state branch
#
# Run it inside the repository checkout. Env: STATE_PASSPHRASE (required),
# STATE_BRANCH (default agent-state), STATE_REMOTE (default origin).
set -euo pipefail

cmd="${1:-}"
dir="${2:-}"
[ -n "$cmd" ] && [ -n "$dir" ] || { echo "usage: $0 pull|push DATA_DIR" >&2; exit 1; }
[ -n "${STATE_PASSPHRASE:-}" ] || { echo "actions-state: STATE_PASSPHRASE is not set" >&2; exit 1; }
branch="${STATE_BRANCH:-agent-state}"
remote="${STATE_REMOTE:-origin}"
mkdir -p "$dir"
dir="$(cd "$dir" && pwd)"
work="$(mktemp -d)"
cleanup() {
  git worktree remove --force "$work/wt" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

gpg_() { gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 "$@" 3<<<"$STATE_PASSPHRASE"; }
has_branch() { git ls-remote --exit-code --heads "$remote" "$branch" >/dev/null 2>&1; }

case "$cmd" in
  pull)
    if ! has_branch; then
      echo "actions-state: no $branch branch yet, starting with an empty database"
      exit 0
    fi
    git fetch --quiet --depth 1 "$remote" "$branch"
    git show "FETCH_HEAD:agent.db.gpg" > "$work/agent.db.gpg"
    gpg_ --decrypt --output "$dir/agent.db" "$work/agent.db.gpg"
    echo "actions-state: restored agent.db from $branch ($(git rev-parse --short FETCH_HEAD))"
    ;;
  push)
    [ -f "$dir/agent.db" ] || { echo "actions-state: $dir/agent.db not found, nothing to save" >&2; exit 1; }
    # A copy through sqlite's backup API, so a database that is still open is saved consistently
    python3 - "$dir/agent.db" "$work/agent.db" <<'PY'
import sqlite3, sys
src, dst = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY
    # A separate worktree, so the job's checkout (and its git credentials) are reused as they are
    if has_branch; then
      git fetch --quiet --depth 1 "$remote" "$branch"
      git worktree add --quiet --detach "$work/wt" FETCH_HEAD
      git -C "$work/wt" checkout --quiet -B "$branch"
    else
      git worktree add --quiet --orphan -b "$branch" "$work/wt"
    fi
    gpg_ --symmetric --cipher-algo AES256 --output "$work/wt/agent.db.gpg" "$work/agent.db"
    printf '%s\n' "Encrypted agent state, written by deploy/actions-state.sh on the main branch." > "$work/wt/README.md"
    git -C "$work/wt" add agent.db.gpg README.md
    git -C "$work/wt" -c user.name="agent-state" -c user.email="agent-state@users.noreply.github.com" \
      commit --quiet -m "state: $(date -u +%Y-%m-%dT%H:%MZ)"
    git -C "$work/wt" push --quiet "$remote" "HEAD:refs/heads/$branch"
    echo "actions-state: saved agent.db to $branch ($(git -C "$work/wt" rev-parse --short HEAD))"
    git worktree remove --force "$work/wt"
    git branch -D "$branch" >/dev/null 2>&1 || true
    ;;
  *)
    echo "usage: $0 pull|push DATA_DIR" >&2
    exit 1
    ;;
esac
