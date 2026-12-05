"""deploy/actions-state.sh: durum GitHub Actions çalışmaları arasında şifreli olarak saklanır."""

import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "actions-state.sh"

# conftest.py replaces subprocess.run with a stub during tests (no real claude calls);
# keep the real one for git/gpg/bash.
_RUN = subprocess.run

pytestmark = pytest.mark.skipif(
    os.name != "posix" or not shutil.which("gpg") or not shutil.which("bash"),
    reason="bash + gpg gerekir (CI: Ubuntu)",
)


def sh(*args, cwd, env=None, check=True):
    return _RUN(list(args), cwd=cwd, env=env, capture_output=True, text=True, check=check)


@pytest.fixture
def repo(tmp_path):
    """Yerel bir 'origin' (bare) ve ondan klonlanmış çalışma kopyası."""
    origin = tmp_path / "origin.git"
    sh("git", "init", "-q", "--bare", str(origin), cwd=tmp_path)
    work = tmp_path / "work"
    sh("git", "clone", "-q", str(origin), str(work), cwd=tmp_path)
    (work / "x.txt").write_text("x\n")
    sh("git", "add", ".", cwd=work)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "init", cwd=work)
    sh("git", "push", "-q", "origin", "HEAD:refs/heads/main", cwd=work)
    return work


def env(**extra):
    return {**os.environ, "STATE_PASSPHRASE": "test-passphrase", **extra}


def state(cmd, repo, data, **extra):
    return sh("bash", str(SCRIPT), cmd, str(data), cwd=repo, env=env(**extra), check=False)


def make_db(path, rows):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE drafts (id INTEGER PRIMARY KEY, post TEXT)")
    db.executemany("INSERT INTO drafts(post) VALUES (?)", [(r,) for r in rows])
    db.commit()
    db.close()


def posts(path):
    db = sqlite3.connect(path)
    try:
        return [r[0] for r in db.execute("SELECT post FROM drafts ORDER BY id")]
    finally:
        db.close()


@pytest.fixture(autouse=True)
def gnupg_home(tmp_path, monkeypatch):
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("GNUPGHOME", str(home))


def test_first_pull_starts_empty(repo, tmp_path):
    data = tmp_path / "data"
    r = state("pull", repo, data)
    assert r.returncode == 0, r.stderr
    assert "starting with an empty database" in r.stdout
    assert not (data / "agent.db").exists()


def test_push_then_pull_restores_the_database(repo, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_db(data / "agent.db", ["gizli taslak 1", "gizli taslak 2"])
    r = state("push", repo, data)
    assert r.returncode == 0, r.stderr

    fresh = tmp_path / "fresh"
    r = state("pull", repo, fresh)
    assert r.returncode == 0, r.stderr
    assert posts(fresh / "agent.db") == ["gizli taslak 1", "gizli taslak 2"]


def remote_branch(repo, name="agent-state"):
    """origin'deki dalın ucu (yerel bir kopya oluşturmadan)."""
    out = sh("git", "ls-remote", "origin", f"refs/heads/{name}", cwd=repo).stdout.split()
    sh("git", "fetch", "-q", "origin", name, cwd=repo)
    return out[0]


def test_state_branch_holds_only_ciphertext(repo, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_db(data / "agent.db", ["gizli taslak"])
    assert state("push", repo, data).returncode == 0
    head = remote_branch(repo)
    names = sh("git", "ls-tree", "--name-only", head, cwd=repo).stdout.split()
    assert sorted(names) == ["README.md", "agent.db.gpg"]
    blob = _RUN(["git", "show", f"{head}:agent.db.gpg"], cwd=repo, capture_output=True).stdout
    assert b"gizli taslak" not in blob and b"SQLite format" not in blob


def test_each_push_is_a_new_commit_and_the_checkout_stays_clean(repo, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_db(data / "agent.db", ["v1"])
    assert state("push", repo, data).returncode == 0
    db = sqlite3.connect(data / "agent.db")
    db.execute("INSERT INTO drafts(post) VALUES ('v2')")
    db.commit()
    db.close()
    assert state("push", repo, data).returncode == 0

    head = remote_branch(repo)
    assert sh("git", "rev-list", "--count", head, cwd=repo).stdout.strip() == "2"
    assert "refs/heads/main" in sh("git", "ls-remote", "--heads", "origin", cwd=repo).stdout
    assert sh("git", "status", "--porcelain", cwd=repo).stdout == ""
    assert len(sh("git", "worktree", "list", cwd=repo).stdout.splitlines()) == 1

    fresh = tmp_path / "fresh"
    assert state("pull", repo, fresh).returncode == 0
    assert posts(fresh / "agent.db") == ["v1", "v2"]


def test_wrong_passphrase_fails(repo, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_db(data / "agent.db", ["x"])
    assert state("push", repo, data).returncode == 0
    r = state("pull", repo, tmp_path / "other", STATE_PASSPHRASE="wrong")
    assert r.returncode != 0


def test_missing_passphrase_or_db(repo, tmp_path):
    r = state("pull", repo, tmp_path / "d", STATE_PASSPHRASE="")
    assert r.returncode == 1 and "STATE_PASSPHRASE" in r.stderr
    r = state("push", repo, tmp_path / "empty")
    assert r.returncode == 1 and "not found" in r.stderr


def test_data_dir_follows_env(monkeypatch, tmp_path):
    import importlib

    import agent.config as config

    monkeypatch.setenv("AGENT_DATA_DIR", str(tmp_path / "state"))
    try:
        assert importlib.reload(config).DATA_DIR == tmp_path / "state"
    finally:
        monkeypatch.delenv("AGENT_DATA_DIR")
        importlib.reload(config)
