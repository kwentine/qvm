"""qvm start: start VMs as systemd user services."""

import argparse
import subprocess
import time

from qvm import qmp
from qvm.common import Error, info

DESCRIPTION = """\
Start VMs in the background, as systemd user services. Shorthand for:

  systemctl --user start qvm-machine@VM.service

Then wait until QEMU is up, or show why it is not. The guest is still booting by then.

A VM that is already running is a success. To stop it: `qvm stop VM`.
"""

START_TIMEOUT = 15  # seconds
POLL_INTERVAL = 0.1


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


def start_command(opts):
    vms = []
    for vm in dict.fromkeys(opts.vms):
        if qmp.is_running(vm):
            info(f"{vm} is already running")
        else:
            vms.append(vm)
    if not vms:
        return
    # All at once: systemd starts them in parallel
    start_units([unit_name(vm) for vm in vms])
    deadline = time.monotonic() + START_TIMEOUT
    errors = []
    for vm in vms:
        try:
            wait_until_up(vm, deadline)
        except Error as e:
            errors.append(str(e))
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
    parser.set_defaults(function=start_command)
