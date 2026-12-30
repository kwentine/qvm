"""Disk images, and qvm create."""

import json
import os
import shlex
import subprocess
from pathlib import Path

from qvm.common import DISKS_DIR, TEMPLATES_DIR, Error, info


def names(directory, suffix):
    """Names of the files with this suffix, without it. A missing directory is empty."""
    return {p.name.removesuffix(suffix) for p in directory.glob(f"*{suffix}") if p.is_file()}


def distinct(directory, suffix):
    """{file: (name, aliases)}. Symbolic links to a file are other names of the same image."""
    groups = {}
    for name in sorted(names(directory, suffix)):
        groups.setdefault((directory / f"{name}{suffix}").resolve(), []).append(name)
    images = {}
    for file, group in groups.items():
        # The file itself, else (it is stored elsewhere) the first link
        links = [name for name in group if (directory / f"{name}{suffix}").is_symlink()]
        name = next((name for name in group if name not in links), group[0])
        images[file] = (name, [alias for alias in group if alias != name])
    return dict(sorted(images.items(), key=lambda item: item[1]))


def human(size):
    """1536 -> 1.5K"""
    for unit in ("B", "K", "M", "G", "T"):
        if size < 1024 or unit == "T":
            return f"{size:.1f}".removesuffix(".0") + unit
        size /= 1024


def allocated(path):
    """Space taken on the host, as shown by du: qcow2 and raw images can be sparse."""
    return human(path.stat().st_blocks * 512)


def image_info(path):
    """Virtual size and backing file, from the header of a qcow2 image."""
    # -U: a running VM holds a lock on its disk, reading the header is harmless
    command = ["qemu-img", "info", "-U", "--output=json", "-f", "qcow2", str(path)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError as e:
        raise Error("qemu-img not found: is QEMU installed?") from e
    if result.returncode:
        info(result.stderr.strip())
        return "?", None
    header = json.loads(result.stdout)
    backing = header.get("full-backing-filename") or header.get("backing-filename")
    return human(header["virtual-size"]), Path(backing) if backing else None


def template_name(backing):
    """The name of a template, or a path for an image that is not one."""
    if backing is None:
        return ""
    file = backing.resolve()
    if template := distinct(TEMPLATES_DIR, ".qcow2").get(file):
        return template[0]
    if file.exists():
        return str(file)
    inside = file.parent == TEMPLATES_DIR.resolve()
    return f"{file.name.removesuffix('.qcow2') if inside else file} (missing!)"


def create_command(opts):
    disk = DISKS_DIR / f"{opts.vm}.qcow2"
    base = Path(opts.base).expanduser()
    if not base.is_file():
        base = TEMPLATES_DIR / f"{opts.base.removesuffix('.qcow2')}.qcow2"
    if not base.is_file():
        raise Error(f"no such file: {base}")
    # qemu-img would overwrite it
    if disk.exists():
        raise Error(f"Already exists: {disk}")

    # The overlay only stores what differs from its backing file (-b).
    # A relative path is relative to the overlay: the data directory can be moved.
    backing = os.path.relpath(base.resolve(), DISKS_DIR.resolve())
    create = ["qemu-img", "create", "-f", "qcow2", "-b", backing, "-F", "qcow2", str(disk)]
    if opts.size:
        create.append(opts.size)
    commands = [["mkdir", "-p", str(DISKS_DIR)], create, ["qemu-img", "info", str(disk)]]
    for command in commands:
        if opts.dry_run:
            print(shlex.join(command))
            continue
        try:
            subprocess.run(command, check=True)
        except FileNotFoundError:
            raise Error(f"{command[0]} not found: is QEMU installed?") from None
        except subprocess.CalledProcessError:
            raise Error(f"failed: {shlex.join(command)}") from None


def add_parser(commands):
    parser = commands.add_parser(
        "create",
        help="create the disk of a VM from a template",
        description="Create the disk of a VM, QVM_DATA_DIR/machines/VM.qcow2:"
        " an overlay of a base image, which must remain in place.",
    )
    parser.add_argument("vm", metavar="VM", help="VM name")
    parser.add_argument(
        "-b",
        "--base",
        metavar="IMAGE",
        default="default",
        help="qcow2 image: a path, or a name in QVM_DATA_DIR/templates (default: %(default)s)",
    )
    parser.add_argument(
        "-s", "--size", help="disk size, e.g. 20G (default: same as the base image)"
    )
    parser.add_argument(
        "-n", "--dry-run", action="store_true", help="print the commands that would be executed"
    )
    parser.set_defaults(function=create_command)
