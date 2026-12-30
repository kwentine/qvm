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


def run(*vms):
    start.start_command(type("Options", (), {"vms": vms}))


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
