import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from app.main import create_app
from conftest import new_client

SCRIPT = Path(__file__).parents[1] / ".github/version.sh"


@pytest.fixture
def repo(tmp_path):
    """Leeres Repository; repo(datei=inhalt) legt einen Commit an, repo.git ruft git auf"""
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false", *args],
                       cwd=root, check=True, capture_output=True)

    def commit(name, text):
        (root / name).write_text(text)
        git("add", ".")
        git("commit", "-m", name)

    commit.git, commit.root = git, root
    git("init", "-b", "main")
    commit("alt.txt", "vor den Versionsnummern")
    return commit


def run(root):
    return subprocess.run([SCRIPT], cwd=root, capture_output=True, text=True)


def number(root):
    r = run(root)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_number_counts_up_with_every_merge(repo):
    repo("VERSION", "2.0\n")
    assert number(repo.root) == "2.0"
    repo("a.txt", "1")
    assert number(repo.root) == "2.1"
    # ein Merge mit mehreren Commits zählt einmal
    repo.git("checkout", "-b", "zweig")
    repo("b.txt", "1")
    repo("b.txt", "2")
    repo.git("checkout", "main")
    repo.git("merge", "--no-ff", "-m", "Merge", "zweig")
    assert number(repo.root) == "2.2"
    for i in range(8):
        repo("c.txt", str(i))
    assert number(repo.root) == "2.10"


def test_bigger_step_through_the_version_file(repo):
    repo("VERSION", "2.0\n")
    repo("a.txt", "1")
    # die Änderung kommt über einen Zweig mit mehreren Commits herein
    repo.git("checkout", "-b", "zweig")
    repo("VERSION", "3.0\n")
    repo("a.txt", "2")
    repo.git("checkout", "main")
    repo.git("merge", "--no-ff", "-m", "Merge", "zweig")
    assert number(repo.root) == "3.0"
    repo("a.txt", "3")
    assert number(repo.root) == "3.1"


@pytest.mark.parametrize("text", ["", "2", "v2.0", "2.0.1", "2.08", "2.x"])
def test_broken_version_file_stops_the_build(repo, text):
    repo("VERSION", text + "\n")
    r = run(repo.root)
    assert r.returncode and not r.stdout


def test_incomplete_history_stops_the_build(repo, tmp_path):
    """Ohne ganze Historie käme eine zu kleine Nummer heraus"""
    repo("VERSION", "2.0\n")
    repo("a.txt", "1")
    subprocess.run(["git", "clone", "--depth", "1", repo.root.as_uri(), str(tmp_path / "flach")], check=True, capture_output=True)
    r = run(tmp_path / "flach")
    assert r.returncode and not r.stdout


def test_app_reports_version_and_build_date(settings):
    app = create_app(replace(settings, version="2.0", built="2026-12-26"), start_scheduler=False)
    st = new_client(app).get("/api/status").json()
    assert (st["version"], st["built"]) == ("2.0", "2026-12-26")
    assert new_client(app).get("/healthz").json()["version"] == "2.0"
