"""qvm config rm"""

import socket
import subprocess
import sys

import pytest


def snapshot(qvm):
    return {p for d in (qvm.data, qvm.config) for p in d.rglob("*")}


@pytest.fixture
def machines(qvm):
    """VMs node-0 and node-1, with everything, from template debian"""
    qvm.image(qvm.data / "templates/debian.qcow2")
    (qvm.data / "iso/dvd.iso").touch()
    for vm in ("node-0", "node-1"):
        (qvm.config / f"user-data/{vm}.yaml").write_text("a: b")
        qvm("create", "-b", "debian", vm)
        qvm("config", "new", vm)
    return qvm


def files_of(qvm, vm):
    return {
        qvm.disk(vm),
        qvm.toml(vm),
        qvm.config / f"user-data/{vm}.yaml",
        qvm.data / f"localds/{vm}",
        qvm.data / f"localds/{vm}/user-data",
        qvm.data / f"localds/{vm}/meta-data",
    }


def rm(qvm, *args, answer=""):
    command = [sys.executable, "-m", "qvm", "config", "rm", *args]
    return subprocess.run(
        command, env=qvm.env, input=answer, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize("option", ["-y", "--yes"])
def test_yes(machines, option):
    before = snapshot(machines)
    machines("config", "rm", option, "node-0")
    assert before - snapshot(machines) == files_of(machines, "node-0")


@pytest.mark.parametrize("answer", ["y\n", "YES\n"])
def test_confirmed(machines, answer):
    before = snapshot(machines)
    r = rm(machines, "node-0", answer=answer)
    assert r.returncode == 0, r
    assert before - snapshot(machines) == files_of(machines, "node-0")
    for path in files_of(machines, "node-0"):
        if path.name not in ("user-data", "meta-data"):
            assert str(path) in r.stdout


@pytest.mark.parametrize("answer", ["", "\n", "n\n", "yep\n"])
def test_declined(machines, answer):
    before = snapshot(machines)
    r = rm(machines, "node-0", answer=answer)
    assert (r.returncode, "Nothing removed" in r.stderr) == (1, True)
    assert snapshot(machines) == before


def test_several(machines):
    before = snapshot(machines)
    machines("config", "rm", "-y", "node-0", "node-1", "node-0")
    removed = files_of(machines, "node-0") | files_of(machines, "node-1")
    assert before - snapshot(machines) == removed


def test_one_unknown_removes_nothing(machines):
    before = snapshot(machines)
    r = machines("config", "rm", "-y", "node-0", "typo", ok=False)
    assert "No such VM: typo" in r.stderr
    assert snapshot(machines) == before


# Each would reach another directory, e.g. localds/ itself
@pytest.mark.parametrize("name", ["", ".", "..", "../templates", "node-0/", "/etc"])
def test_dangerous_names(machines, name):
    before = snapshot(machines)
    assert "Not a VM name" in machines("config", "rm", "-y", "--", name, ok=False).stderr
    assert snapshot(machines) == before


def test_running(machines):
    before = snapshot(machines)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(machines.runtime / "node-0.qmp"))
        sock.listen()
        assert "is running" in machines("config", "rm", "-y", "node-0", ok=False).stderr
    assert snapshot(machines) == before


def test_disk_used_as_template(machines):
    machines("create", "-b", machines.disk("node-0"), "child")
    before = snapshot(machines)
    r = machines("config", "rm", "-y", "node-0", ok=False)
    assert "The disk of node-0 is the template of child" in r.stderr
    assert snapshot(machines) == before
    machines("config", "rm", "-y", "node-0", "child")


def test_shared_user_data(machines):
    machines("config", "new", "linked", "--user-data", "node-0")
    source = machines.config / "user-data/node-0.yaml"
    link = machines.config / "user-data/linked.yaml"
    r = rm(machines, "node-0", answer="y\n")
    assert f"{source}: used by linked" in r.stdout
    assert source.exists()
    assert not machines.disk("node-0").exists()
    # The other way around: only the link goes
    r = rm(machines, "linked", answer="y\n")
    assert "only the link" in r.stdout
    assert (source.exists(), link.is_symlink()) == (True, False)


def test_shared_user_data_removed_with_its_users(machines):
    machines("config", "new", "linked", "--user-data", "node-0")
    machines("config", "rm", "-y", "node-0", "linked")
    assert [p.name for p in (machines.config / "user-data").iterdir()] == ["node-1.yaml"]


def test_links_are_not_followed(machines, tmp_path):
    """The seed, or something inside, may be a link to files of yours."""
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "file").touch()
    (machines.data / "localds/node-0/link").symlink_to(precious)
    machines("config", "rm", "-y", "node-0")
    (machines.data / "localds/only").symlink_to(precious)
    machines("config", "rm", "-y", "only")
    assert (precious / "file").exists()


def test_extra_disks_are_kept(machines, tmp_path):
    extra = tmp_path / "extra.raw"
    extra.touch()
    machines.toml("node-0").write_text(f'[qvm]\ndisks = ["{extra}"]\n')
    r = rm(machines, "node-0", answer="y\n")
    assert f"{extra}: extra disk" in r.stdout
    assert extra.exists()


def test_invalid_configuration_can_be_removed(machines):
    machines.toml("node-0").write_text("[bad")
    machines("config", "rm", "-y", "node-0")
