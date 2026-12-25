"""qvm stop, against a fake QEMU."""

import json
import socket
import threading

import pytest

from qvm import qmp


class FakeQemu(threading.Thread):
    """Speaks QMP, exits after some presses of the power button."""

    def __init__(self, path, presses):
        super().__init__(daemon=True)
        self.path, self.presses, self.received = path, presses, []
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path))
        self.server.listen()

    def run(self):
        client, _ = self.server.accept()
        with self.server, client, client.makefile("rw") as stream:
            print('{"QMP": {}}', file=stream, flush=True)
            for line in stream:
                self.received.append(json.loads(line)["execute"])
                print('{"return": {}}', file=stream, flush=True)
                if self.received.count("system_powerdown") == self.presses:
                    break
        self.path.unlink()


@pytest.fixture
def stop(tmp_path, monkeypatch, capsys):
    """Run `qvm stop vm`, return its messages."""
    monkeypatch.setattr(qmp, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(qmp, "PRESS_INTERVAL", 0.05)

    def stop():
        qmp.stop_command(type("Options", (), {"vm": "vm"}))
        return capsys.readouterr().err

    return stop


@pytest.mark.parametrize("presses", [1, 3])
def test_presses_until_qemu_exits(tmp_path, stop, presses):
    qemu = FakeQemu(tmp_path / "vm.qmp", presses)
    qemu.start()
    assert "vm is off" in stop()
    qemu.join(5)
    assert qemu.received == ["qmp_capabilities"] + ["system_powerdown"] * presses


def test_not_running_is_a_success(stop):
    assert "vm is not running" in stop()


def test_dead_socket(tmp_path, stop):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(tmp_path / "vm.qmp"))
    assert "vm is not running" in stop()


def test_run_refuses_a_running_vm(qvm, tmp_path):
    qvm.disk("vm").touch()
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(qvm.runtime / "vm.qmp"))
        sock.listen()
        assert "already running" in qvm("run", "--user-net", "vm", ok=False).stderr
