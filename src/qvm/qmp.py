"""qvm stop, and the QMP control socket of the VMs (QEMU Machine Protocol).

https://www.qemu.org/docs/master/interop/qmp-spec.html
"""

import argparse
import json
import socket
import sys

from qvm.common import RUNTIME_DIR, Error, info

DESCRIPTION = """\
Shut a VM down cleanly: press its power button, wait until QEMU exits.

The button is an ACPI event, that the guest OS is free to ignore. It does so early
in its boot, hence the button is pressed again every few seconds.

There is no time limit: interrupt with Ctrl-C, the VM keeps running
(qvm-machine@.service sets a limit with TimeoutStopSec=).

A VM that is not running is a success.
"""

PRESS_INTERVAL = 5  # seconds


def socket_path(vm):
    return RUNTIME_DIR / f"{vm}.qmp"


def is_running(vm):
    """Whether QEMU listens on the socket. A crash can leave a dead one behind."""
    with socket.socket(socket.AF_UNIX) as sock:
        sock.setblocking(False)
        try:
            sock.connect(str(socket_path(vm)))
        except (FileNotFoundError, ConnectionRefusedError):
            return False
        except BlockingIOError:
            pass  # QEMU is there, busy with other clients
    return True


def is_ready(vm):
    """Whether QEMU answers a command, which it does once the VM is set up.
    The socket alone is not enough: QEMU opens it before the disks and the network."""
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(1)
        try:
            sock.connect(str(socket_path(vm)))
            with sock.makefile("r") as replies:
                replies.readline()  # greeting
                send(sock, "qmp_capabilities")
                return "return" in replies.readline()
        except OSError:  # no socket, no answer in time, or QEMU exited
            return False


def send(sock, command):
    sock.sendall(json.dumps({"execute": command}).encode() + b"\n")


def shut_down(sock, vm):
    """Return when QEMU closes the connection, which it does on exit.

    QMP is a dialogue in JSON, one object per line:
      QEMU    {"QMP": {"version": ...}}             greeting
      client  {"execute": "qmp_capabilities"}       leaves the negotiation mode
      QEMU    {"return": {}}
      client  {"execute": "system_powerdown"}       presses the button
      QEMU    {"event": "POWERDOWN", ...}, {"return": {}}
      QEMU    {"event": "SHUTDOWN", ...}            the guest is off
    """
    # QEMU serves one client at a time: the greeting waits for the previous one to leave
    if not sock.recv(4096):
        return
    send(sock, "qmp_capabilities")
    send(sock, "system_powerdown")
    info(f"Asked {vm} to power off")
    # The replies carry nothing we need: only silence and end of file matter
    sock.settimeout(PRESS_INTERVAL)
    while True:
        try:
            if not sock.recv(4096):
                return
        except TimeoutError:
            send(sock, "system_powerdown")


def stop_command(opts):
    vm = opts.vm
    with socket.socket(socket.AF_UNIX) as sock:
        try:
            sock.connect(str(socket_path(vm)))
        except (FileNotFoundError, ConnectionRefusedError):
            info(f"{vm} is not running")
            return
        except OSError as e:
            raise Error(f"{socket_path(vm)}: {e.strerror or e}") from e
        try:
            shut_down(sock, vm)
        except (BrokenPipeError, ConnectionResetError):
            pass  # QEMU exited while we were talking to it
        except KeyboardInterrupt:
            sys.exit(f"\nINFO: Interrupted: {vm} may still be running")
    info(f"{vm} is off")


def add_parser(commands):
    parser = commands.add_parser(
        "stop",
        help="shut a VM down cleanly",
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("vm", metavar="VM", help="VM name")
    parser.set_defaults(function=stop_command)
