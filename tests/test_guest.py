"""qvm run and qvm stop with a real guest: neither KVM nor the bridge are needed.

    QVM_TEST_IMAGE=~/debian.qcow2 uv run pytest tests/test_guest.py

The image is not modified. It must react to the power button, show a login prompt on
the serial console, and have booted once: Debian's first boot wizard waits for a key.
A test takes about a minute without KVM.
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

IMAGE = os.environ.get("QVM_TEST_IMAGE")
pytestmark = pytest.mark.skipif(not IMAGE, reason="QVM_TEST_IMAGE is not set")


def alive(pid):
    """Neither gone nor a zombie (a container may lack an init process to reap it)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")")[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


@pytest.fixture
def guest(qvm, tmp_path):
    """Boot VM `vm`, return its PID and the file its serial console is written to."""
    qvm("create", "-b", Path(IMAGE).expanduser().resolve(), "vm")
    serial = tmp_path / "serial"
    accel = "kvm" if os.access("/dev/kvm", os.W_OK) else "tcg,thread=multi"
    qvm.toml("vm").write_text(
        f'[qvm]\nmemory = "2G"\n[qemu]\naccel = "{accel}"\ncpu = "max"\nserial = "file:{serial}"\n'
    )
    qvm("run", "--daemonize", "--user-net", "vm")
    pid = int((qvm.runtime / "vm.pid").read_text())
    yield pid, serial
    if alive(pid):
        os.kill(pid, signal.SIGTERM)


def check_clean_shutdown(qvm, pid, serial):
    assert not alive(pid)
    assert "reboot: Power down" in serial.read_text(errors="replace")
    assert list(qvm.runtime.iterdir()) == []  # QEMU removes its socket and pid file


def test_stop_during_boot(qvm, guest):
    """The first presses are lost. Two concurrent stops, and an interrupted one."""
    pid, serial = guest
    command = [sys.executable, "-m", "qvm", "stop", "vm"]
    time.sleep(2)
    with subprocess.Popen(command, env=qvm.env) as interrupted:
        time.sleep(1)
        interrupted.send_signal(signal.SIGINT)
    assert interrupted.returncode == 1
    assert alive(pid)
    with subprocess.Popen(command, env=qvm.env) as other:
        qvm("stop", "vm")
    assert other.returncode == 0
    check_clean_shutdown(qvm, pid, serial)


def test_stop_booted(qvm, guest):
    pid, serial = guest
    deadline = time.monotonic() + 90
    while not (serial.exists() and "login:" in serial.read_text(errors="replace")):
        assert time.monotonic() < deadline, "no login prompt"
        time.sleep(1)
    qvm("stop", "vm")
    check_clean_shutdown(qvm, pid, serial)
