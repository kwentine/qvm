"""qvm start: start VMs as systemd user services."""

import argparse
import socket
import subprocess
import time

from qvm import qmp
from qvm.common import Error, info

DESCRIPTION = """\
Start VMs in the background, as systemd user services. Shorthand for:

  systemctl --user start qvm-machine@VM.service

Then wait until QEMU is up, or show why it is not. The guest is still booting by then:
with --wait, also wait until its SSH server answers at VM.qvm0.lan.

A VM that is already running is a success. To stop it: `qvm stop VM`.
"""

START_TIMEOUT = 15  # seconds
SSH_TIMEOUT = 120
DOMAIN = "qvm0.lan"  # as in config/dnsmasq.conf
POLL_INTERVAL = 0.1
SSH_POLL_INTERVAL = 0.5


def unit_name(vm):
    return f"qvm-machine@{vm}.service"


def output(*command):
    """What a command prints. Errors are left for the user to see."""
    try:
        return subprocess.run(command, stdout=subprocess.PIPE, text=True, check=False).stdout
    except FileNotFoundError:
        raise Error(f"{command[0]} not found: use `qvm run -d` without systemd") from None


def properties(unit, *names):
    lines = output("systemctl", "--user", "show", "-p", ",".join(names), unit).splitlines()
    return dict(line.split("=", 1) for line in lines)


def start_units(units):
    command = ["systemctl", "--user", "start", *units]
    info(" ".join(command))
    try:
        status = subprocess.run(command, check=False).returncode
    except FileNotFoundError:
        raise Error("systemctl not found: use `qvm run -d` without systemd") from None
    if status:
        raise Error("systemctl failed. Are the units installed? make install-helpers")


def wait_until_up(vm, deadline):
    """The unit is Type=exec: for systemd, it is started as soon as `qvm run` is executed.
    What goes wrong next (bridge down, disk in use...) is only in the journal."""
    unit = unit_name(vm)
    while not qmp.is_ready(vm):
        state = properties(unit, "ActiveState", "InvocationID")
        if state.get("ActiveState") in ("failed", "inactive"):
            # The invocation ID selects the messages of this start, not of previous ones
            invocation = f"_SYSTEMD_INVOCATION_ID={state.get('InvocationID')}"
            log = output("journalctl", "--user", "-q", "-o", "cat", "-n", "10", invocation)
            raise Error(
                f"{vm} did not start\n{log or f'See: journalctl --user -u {unit}'}".rstrip()
            )
        if time.monotonic() > deadline:
            raise Error(f"{vm}: no answer from QEMU. See: journalctl --user -u {unit}")
        time.sleep(POLL_INTERVAL)
    info(f"{vm} is running")


def ssh_answers(host):
    """An SSH server speaks first: SSH-2.0-OpenSSH_... No need to log in.
    An unknown host name is an OSError too: the guest did not ask for its address yet."""
    try:
        with socket.create_connection((host, 22), timeout=2) as sock:
            return sock.recv(4) == b"SSH-"
    except OSError:
        return False


def wait_for_ssh(vm, deadline):
    host = f"{vm}.{DOMAIN}"
    while not ssh_answers(host):
        if not qmp.is_running(vm):
            raise Error(f"{vm} stopped before its SSH server was up")
        if time.monotonic() > deadline:
            raise Error(f"{vm} is running, but there is no SSH server at {host}")
        time.sleep(SSH_POLL_INTERVAL)
    info(f"{vm} is ready: SSH server up at {host}")


def for_each(vms, wait, timeout):
    """Wait for each VM, with a common deadline. Return those that made it, and the errors."""
    deadline = time.monotonic() + timeout
    done, errors = [], []
    for vm in vms:
        try:
            wait(vm, deadline)
            done.append(vm)
        except Error as e:
            errors.append(str(e))
    return done, errors


def start_command(opts):
    up, vms, errors = [], [], []
    for vm in dict.fromkeys(opts.vms):
        if qmp.is_running(vm):
            info(f"{vm} is already running")
            up.append(vm)
        else:
            vms.append(vm)
    if vms:
        # All at once: systemd starts them in parallel
        start_units([unit_name(vm) for vm in vms])
        started, errors = for_each(vms, wait_until_up, START_TIMEOUT)
        up += started
    if opts.wait and up:
        info(f"Waiting for SSH: {', '.join(up)}")
        errors += for_each(up, wait_for_ssh, SSH_TIMEOUT)[1]
    if errors:
        raise Error("\nERROR: ".join(errors))


def add_parser(commands):
    parser = commands.add_parser(
        "start",
        help="start VMs in the background, with systemd",
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("vms", metavar="VM", nargs="+", help="VM name")
    parser.add_argument(
        "-w",
        "--wait",
        action="store_true",
        help=f"wait until the SSH server of the VMs answers (at most {SSH_TIMEOUT} seconds)",
    )
    parser.set_defaults(function=start_command)
