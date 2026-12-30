"""qvm start, against a fake systemd and a fake QEMU."""

import json
import socket
import threading

import pytest

from qvm import qmp, start
from qvm.common import Error


def fake_qemu(path, answers):
    """Greets, then answers commands or exits, like a QEMU that finds its disk missing."""
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path))
    server.listen()

    def serve():
        with server, server.accept()[0] as client, client.makefile("rw") as stream:
            print('{"QMP": {}}', file=stream, flush=True)
            if answers:
                assert json.loads(stream.readline())["execute"] == "qmp_capabilities"
                print('{"return": {}}', file=stream, flush=True)

    threading.Thread(target=serve, daemon=True).start()


@pytest.fixture
def systemd(tmp_path, monkeypatch):
    """Records the units started. VMs named bad* fail, half* fail after opening their socket."""
    started = []

    def start_units(units):
        started.extend(units)
        for unit in units:
            vm = unit.removeprefix("qvm-machine@").removesuffix(".service")
            if not vm.startswith("bad"):
                fake_qemu(tmp_path / f"{vm}.qmp", answers=not vm.startswith("half"))

    def output(command, *args):
        if command == "journalctl":
            assert args[-1] == "_SYSTEMD_INVOCATION_ID=abc"
            return "ERROR: Bridge qvm0 is down\n"
        return "ActiveState=failed\nInvocationID=abc\n"

    monkeypatch.setattr(qmp, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(start, "start_units", start_units)
    monkeypatch.setattr(start, "output", output)
    return started


def run(*vms, wait=False):
    start.start_command(type("Options", (), {"vms": vms, "wait": wait}))


def test_start(systemd, capsys):
    run("a", "b", "a")
    assert systemd == ["qvm-machine@a.service", "qvm-machine@b.service"]
    err = capsys.readouterr().err
    assert "a is running" in err and "b is running" in err


def test_already_running(systemd, tmp_path, capsys):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(tmp_path / "vm.qmp"))
        sock.listen()
        run("vm")
    assert systemd == []
    assert "vm is already running" in capsys.readouterr().err


@pytest.mark.parametrize("vm", ["bad", "half"])
def test_failure_shows_the_journal(systemd, vm):
    with pytest.raises(Error, match=f"{vm} did not start\nERROR: Bridge qvm0 is down"):
        run(vm)


def test_one_failure_does_not_hide_the_others(systemd, capsys):
    with pytest.raises(Error) as error:
        run("bad1", "good", "bad2")
    assert "good is running" in capsys.readouterr().err
    assert "bad1 did not start" in str(error.value) and "bad2 did not start" in str(error.value)


def test_no_answer(systemd, monkeypatch):
    monkeypatch.setattr(start, "START_TIMEOUT", 0)
    monkeypatch.setattr(start, "output", lambda *args: "ActiveState=active\nInvocationID=abc\n")
    with pytest.raises(Error, match="no answer from QEMU"):
        run("bad")


@pytest.fixture
def guests(monkeypatch):
    """SSH servers by host name: how many probes fail before they answer."""
    probes = {}

    def ssh_answers(host):
        probes[host] -= 1
        return probes[host] < 0

    monkeypatch.setattr(start, "ssh_answers", ssh_answers)
    monkeypatch.setattr(start, "SSH_POLL_INTERVAL", 0)
    monkeypatch.setattr(qmp, "is_running", lambda vm: vm == "old")
    return probes


def test_wait_for_ssh(systemd, guests, capsys):
    """Also for a VM that was already running."""
    guests["old.qvm0.lan"] = 3
    run("old", wait=True)
    assert systemd == []
    assert "old is ready: SSH server up at old.qvm0.lan" in capsys.readouterr().err


def test_wait_only_for_vms_that_started(systemd, guests):
    guests["good.qvm0.lan"] = 0
    with pytest.raises(Error, match="^bad did not start"):
        run("bad", "good", wait=True)
    assert guests == {"good.qvm0.lan": -1}


def test_guest_stops_while_booting(systemd, guests):
    guests["vm.qvm0.lan"] = 9
    with pytest.raises(Error, match="vm stopped before its SSH server was up"):
        run("vm", wait=True)


def test_no_ssh_server(systemd, guests, monkeypatch):
    monkeypatch.setattr(start, "SSH_TIMEOUT", 0)
    guests["old.qvm0.lan"] = 9
    with pytest.raises(Error, match="old is running, but there is no SSH server"):
        run("old", wait=True)


@pytest.mark.parametrize(
    "banner, expected", [(b"SSH-2.0-x\r\n", True), (b"HTTP/1.1", False), (b"", False)]
)
def test_ssh_banner(monkeypatch, banner, expected):
    ours, theirs = socket.socketpair()
    theirs.sendall(banner)
    theirs.close()
    monkeypatch.setattr(socket, "create_connection", lambda address, timeout: ours)
    assert start.ssh_answers("vm") is expected
