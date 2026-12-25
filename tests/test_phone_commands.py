"""phone/run.sh against a throwaway git "GitHub", with a stand-in for streamlit that records how it was started."""

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from phone import pick_pull_request

ROOT = Path(__file__).resolve().parents[1]

FAKE_PYTHON = f"""#!/usr/bin/env bash
if [ "$1 $2" = "-m streamlit" ]; then
    {{ pwd; echo "$*"; echo "db=${{SPOTON_DB_DIR:-real}} raw=${{SPOTON_RAW_DIR:-real}} archive=${{SPOTON_ARCHIVE_DIR:-real}}"; cat version.txt; }}
    [ -z "${{SPOTON_DB_DIR:-}}" ] || echo changed > "$SPOTON_DB_DIR/transactions.csv"
    exit 0
fi
if [ "$1 $2" = "-m pip" ]; then echo "PIP $*"; exit "${{FAKE_PIP_EXIT:-0}}"; fi
exec {sys.executable} "$@"
"""


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True,
    )


def pull(number, ref="change", repo="AvivLevi815/SpotOn", title="A change"):
    return {"number": number, "title": title, "head": {"ref": ref, "repo": {"full_name": repo} if repo else None}}


@pytest.fixture
def phone(tmp_path):
    for port in (8501, 8502):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                pytest.skip(f"port {port} is in use")

    dev, remote, repo = tmp_path / "dev", tmp_path / "remote.git", tmp_path / "SpotOn"
    dev.mkdir()
    git(dev, "init", "-q", "-b", "main")
    shutil.copytree(ROOT / "phone", dev / "phone", ignore=shutil.ignore_patterns("__pycache__"))
    (dev / "requirements.txt").write_text("a==1\n")
    (dev / "version.txt").write_text("v1\n")
    (dev / ".gitignore").write_text(".venv/\n/db/\n/data/\n__pycache__/\n")
    git(dev, "add", "-A")
    git(dev, "commit", "-qm", "v1")
    git(tmp_path, "clone", "-q", "--bare", str(dev), str(remote))
    git(dev, "remote", "add", "origin", str(remote))
    git(tmp_path, "clone", "-q", str(remote), str(repo))

    (repo / ".venv/bin").mkdir(parents=True)
    fake = repo / ".venv/bin/python"
    fake.write_text(FAKE_PYTHON)
    fake.chmod(0o755)
    shutil.copy(repo / "requirements.txt", repo / ".venv/.spoton-requirements")
    (repo / "db").mkdir()
    (repo / "db/transactions.csv").write_text("real\n")

    class Phone:
        pass

    p = Phone()
    p.dev, p.repo, p.state, p.pulls = dev, repo, tmp_path / "state", tmp_path / "pulls.json"
    p.pulls.write_text("[]")

    def push(branch, **files):
        git(dev, "checkout", "-q", "-B", branch)
        for name, text in files.items():
            (dev / f"{name}.txt").write_text(text)
        git(dev, "commit", "-qam", branch)
        git(dev, "push", "-qf", "origin", branch)

    def run(*args, **env):
        return subprocess.run(
            ["bash", str(repo / "phone/run.sh"), *args], capture_output=True, text=True, timeout=60,
            env={**os.environ, "SPOTON_STATE": str(p.state), "SPOTON_PULLS_URL": p.pulls.as_uri(), **env},
        )

    p.push, p.run = push, run
    return p


def test_start_updates_and_uses_the_real_data(phone):
    phone.push("main", version="v2\n")
    result = phone.run()
    assert result.returncode == 0, result.stderr
    assert "v2" in result.stdout
    assert "db=real raw=real archive=real" in result.stdout
    assert "--server.address 127.0.0.1 --server.port 8501" in result.stdout
    assert "PIP" not in result.stdout


def test_start_without_internet_uses_the_version_already_here(phone):
    git(phone.repo, "remote", "set-url", "origin", "/nowhere")
    result = phone.run()
    assert result.returncode == 0
    assert "Couldn't reach GitHub" in result.stdout and "v1" in result.stdout


def test_changed_libraries_are_installed_once(phone):
    phone.push("main", requirements="a==2\n")
    assert "PIP" in phone.run().stdout
    assert "PIP" not in phone.run().stdout


def test_failed_library_install_still_starts_and_is_retried(phone):
    phone.push("main", requirements="a==2\n")
    result = phone.run(FAKE_PIP_EXIT="1")
    assert "Couldn't update the libraries" in result.stdout and "8501" in result.stdout
    assert "PIP" in phone.run().stdout


def test_try_runs_the_change_on_a_copy_and_leaves_everything_real_alone(phone):
    phone.push("change", version="proposed\n")
    phone.pulls.write_text(json.dumps([pull(25)]))
    result = phone.run("try")
    assert result.returncode == 0, result.stderr
    assert "proposed" in result.stdout and "--server.port 8502" in result.stdout
    assert f"db={phone.state}/try/data/db raw={phone.state}/try/data/raw archive={phone.state}/try/data/archive" in result.stdout
    assert (phone.state / "try/data/db/transactions.csv").read_text() == "changed\n"
    assert (phone.repo / "db/transactions.csv").read_text() == "real\n"
    assert (phone.repo / "version.txt").read_text() == "v1\n"


def test_trying_again_picks_up_a_revised_change_and_a_fresh_copy(phone):
    phone.pulls.write_text(json.dumps([pull(25)]))
    phone.push("change", version="first\n")
    phone.run("try")
    (phone.repo / "db/transactions.csv").write_text("newer real\n")
    (phone.state / "try/data/db/leftover.csv").write_text("x")
    phone.push("change", version="second\n")
    result = phone.run("try", "25")
    assert "second" in result.stdout, result.stdout + result.stderr
    assert not (phone.state / "try/data/db/leftover.csv").exists()
    assert (phone.repo / "db/transactions.csv").read_text() == "newer real\n"


def test_try_with_nothing_open_does_not_start(phone):
    result = phone.run("try")
    assert result.returncode == 1
    assert "nothing to try" in result.stderr and "8502" not in result.stdout


def test_unknown_command_explains_itself(phone):
    result = phone.run("tyr")
    assert result.returncode == 1 and "Use: spoton" in result.stdout


def test_newest_of_our_own_pull_requests_is_picked():
    pulls = [pull(24), pull(26), pull(99, repo="stranger/SpotOn"), pull(98, repo=None)]
    assert pick_pull_request.pick(pulls, "")["number"] == 26


@pytest.mark.parametrize("pulls, number, message", [
    ([pull(99, repo="stranger/SpotOn")], "99", "outside your repository"),
    ([pull(99, repo="stranger/SpotOn")], "", "nothing to try"),
    ([pull(99, ref="-evil")], "", "nothing to try"),
    ([pull(25)], "26", "no open pull request"),
    ([pull(25)], "abc", "number"),
])
def test_pull_requests_that_must_not_run(pulls, number, message):
    with pytest.raises(ValueError, match=message):
        pick_pull_request.pick(pulls, number)
