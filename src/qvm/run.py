"""qvm run: boot a VM."""

import argparse
import hashlib
import os
import random
import shlex
from dataclasses import MISSING, fields, replace
from pathlib import Path

from qvm import qmp
from qvm.common import CONFIGS_DIR, DISKS_DIR, ISO_DIR, RUNTIME_DIR, SEEDS_DIR, Error, info
from qvm.machine import TYPES, Machine, load_config, qemu_option

DESCRIPTION = """\
Boot a VM from its disk, QVM_DATA_DIR/machines/VM.qcow2.

If directory QVM_DATA_DIR/localds/VM exists (see `qvm localds`),
it is attached as cloud-init NoCloud data source.

Optional settings are read from QVM_CONFIG_DIR/machines/VM.toml (see `qvm config new`).
"""

BRIDGE = "qvm0"


# Default QEMU options
# Override using the [qemu] section in the configuration file.
QEMU_DEFAULTS = {
    "accel": "kvm",
    "cpu": "host",
    "serial": "mon:pty",
    "display": "none",
}
# QEMU options derived from [qvm]: a [qemu] entry with the same key wins
SHORTHANDS = {"smp": "cpus", "m": "memory", "cdrom": "cdrom"}


def find_iso(name):
    """A path, or a name in QVM_DATA_DIR/iso."""
    path = Path(name).expanduser()
    if path.is_file():
        return path.absolute()
    if (found := ISO_DIR / f"{name}.iso").is_file():
        return found
    raise Error(f"no such file: {name} (nor {found})")


def drive(path):
    """-drive for a virtio disk. Not qcow2 means raw: QEMU guessing the format of
    a raw image would let the guest turn it into a qcow2 pointing to host files."""
    disk_format = "qcow2" if path.suffix == ".qcow2" else "raw"
    return ["-drive", f"file={path},format={disk_format},if=virtio"]


def stable_mac(vm):
    """Same name, same MAC, same DHCP lease, same IP.
    52:54:00 is the prefix QEMU uses for its own default MACs."""
    digest = hashlib.sha256(vm.encode()).hexdigest()
    return f"52:54:00:{digest[0:2]}:{digest[2:4]}:{digest[4:6]}"


def qemu_args(opts):
    """The qemu-system-x86_64 arguments that boot the VM."""
    vm = opts.vm
    disk = Path(opts.disk or DISKS_DIR / f"{vm}.qcow2")
    if not disk.is_file():
        raise Error(f"Disk file not found: {disk}")

    config = Path(opts.config or CONFIGS_DIR / f"{vm}.toml")
    qvm, qemu = load_config(config) if opts.config or config.exists() else ({}, {})
    # Precedence: command line, then [qvm], then defaults. [qemu] wins over all of them (below).
    command_line = {f.name: getattr(opts, f.name) for f in fields(Machine)}
    command_line = {key: value for key, value in command_line.items() if value is not None}
    machine = replace(Machine(**qvm), **command_line)
    for key, shorthand in SHORTHANDS.items():
        if key in qemu and shorthand in qvm.keys() | command_line.keys():
            info(f"[qemu] {key} overrides {shorthand}")

    # Options a [qemu] entry with the same key replaces
    options = {"name": vm, "smp": str(machine.cpus), "m": machine.memory} | QEMU_DEFAULTS
    if machine.cdrom and "cdrom" not in qemu:
        options["cdrom"] = str(find_iso(machine.cdrom))
    args = []
    for key, value in options.items():
        args += qemu_option(key, qemu.get(key, value))

    # First virtio disk: the VM boots from /dev/vda, extra disks are vdb, vdc...
    args += drive(disk.absolute())
    for name in machine.disks:
        path = Path(name).expanduser()
        if not path.is_file():
            raise Error(f"Disk file not found: {path}")
        args += drive(path.absolute())

    # Add cloud-init local data source.
    # QEMU's vvfat driver presents the directory to the VM as a VFAT disk
    # Explicit with --disk: no seed unless --cloud-init
    if opts.cloud_init:
        localds = Path(opts.cloud_init)
        if not localds.is_dir():
            raise Error(f"Not a directory: {localds}")
    else:
        localds = None if opts.disk else SEEDS_DIR / vm
    if localds and localds.is_dir():
        vvfat = f"file.driver=vvfat,file.dir={localds.absolute()},file.label=CIDATA"
        args += ["-drive", f"if=virtio,format=raw,read-only=on,{vvfat}"]

    if opts.user_net:
        port = random.randrange(2200, 2300)
        info(f"SSH host port: {port}")
        args += ["-nic", f"user,model=virtio,hostfwd=tcp::{port}-:22"]
    else:
        if not (opts.dry_run or Path("/sys/class/net", BRIDGE).exists()):
            raise Error(f"Bridge {BRIDGE} is down: nmcli connection up {BRIDGE}")
        mac = machine.mac or stable_mac(vm)
        args += ["-nic", f"bridge,br={BRIDGE},model=virtio,mac={mac}"]

    # Control socket: QMP is the monitor for programs, in JSON. `qvm stop` uses it.
    # QEMU would silently take the socket over from a running VM of the same name.
    if not opts.dry_run and qmp.is_running(vm):
        raise Error(f"{vm} is already running")
    args += ["-qmp", f"unix:{qmp.socket_path(vm)},server=on,wait=off"]

    if opts.daemonize:
        args += ["-daemonize", "-pidfile", str(RUNTIME_DIR / f"{vm}.pid")]

    # Other [qemu] options, after the disks so as not to take /dev/vda
    for key, value in qemu.items():
        if key not in options:
            args += qemu_option(key, value)
    return args


def run_command(opts):
    if not opts.vm:
        if not opts.disk:
            raise Error("VM is required, unless --disk is given")
        opts.vm = Path(opts.disk).stem
    command = ["qemu-system-x86_64", *qemu_args(opts)]
    if opts.dry_run:
        print(shlex.join(["mkdir", "-p", str(RUNTIME_DIR)]))
        print(shlex.join(command))
        return
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    # QEMU replaces this process: same PID, so systemd watches QEMU itself
    try:
        os.execvp(command[0], command)
    except FileNotFoundError:
        raise Error(f"{command[0]} not found: is QEMU installed?") from None


def add_parser(commands):
    parser = commands.add_parser(
        "run",
        help="boot a VM",
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-n", "--dry-run", action="store_true", help="print the commands that would be executed"
    )
    parser.add_argument(
        "-d",
        "--daemonize",
        action="store_true",
        help="run QEMU in the background (pid file in QVM_RUNTIME_DIR)",
    )
    parser.add_argument(
        "-u",
        "--user-net",
        action="store_true",
        help="user mode networking instead of the bridge: SSH is forwarded from a host port",
    )
    parser.add_argument(
        "vm", metavar="VM", nargs="?", help="VM name (default: the --disk file name)"
    )

    paths = parser.add_argument_group("paths", "Given, the default location is not searched.")
    paths.add_argument(
        "--disk", metavar="PATH", help="boot disk path (default: QVM_DATA_DIR/machines/VM.qcow2)"
    )
    paths.add_argument(
        "--config",
        metavar="PATH",
        help="configuration file (default: QVM_CONFIG_DIR/machines/VM.toml)",
    )
    paths.add_argument(
        "--cloud-init",
        metavar="DIR",
        help="NoCloud seed directory (default: QVM_DATA_DIR/localds/VM, none with --disk)",
    )

    # Generated from the Machine schema
    machine = parser.add_argument_group(
        "machine",
        "The [qvm] table of the configuration file, overridden from the command line."
        " A [qemu] entry for the same QEMU option wins over both.",
    )
    for f in fields(Machine):
        _, parse, _ = TYPES[f.type]
        metavar = "A,B..." if f.type == list[str] else f.name.upper()
        text = f.metadata["help"]
        if f.default not in ("", MISSING):
            text += f" (default: {f.default})"
        machine.add_argument(f"--{f.name}", type=parse, metavar=metavar, help=text)
    parser.set_defaults(function=run_command)
