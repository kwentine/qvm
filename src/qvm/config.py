"""qvm config: list what qvm knows about, create configuration files."""

import argparse
import os
import re
import shlex
import tomllib

from qvm import qmp
from qvm.common import (
    CONFIGS_DIR,
    DISKS_DIR,
    ISO_DIR,
    SEEDS_DIR,
    TEMPLATES_DIR,
    USER_DATA_DIR,
    Error,
    info,
)
from qvm.images import allocated, distinct, human, image_info, names, template_name
from qvm.seed import seed_status

# Written by `new`, unless there is a configuration to copy.
# The commented values are the defaults of qvm run.
SKELETON = """\
# Configuration of VM {vm}, read by qvm run.
# All settings are optional: uncomment those to change.
# More examples: config/machine.example.toml in the qvm repository

[qvm]
# cpus = 4
# memory = "8G"
# cdrom = ""      # ISO: a path, or a name listed by `qvm config list iso`
# mac = ""        # default: derived from the VM name
# disks = []      # paths of extra disks

[qemu]
# Any QEMU option: key = "value" gives -key value
# display = "gtk"
"""


def list_machines():
    # A machine can have a configuration and no disk yet. default.toml is a model for `new`.
    disks, configs = names(DISKS_DIR, ".qcow2"), names(CONFIGS_DIR, ".toml") - {"default"}
    for vm in sorted(disks | configs):
        disk = DISKS_DIR / f"{vm}.qcow2"
        size, backing = image_info(disk) if vm in disks else ("no disk", None)
        yield {
            "NAME": vm,
            "SIZE": size,
            "USED": allocated(disk) if vm in disks else "",
            "TEMPLATE": template_name(backing),
            "CLOUD-INIT": seed_status(vm),
            "CONFIG": "yes" if vm in configs else "",
            "STATE": "running" if qmp.is_running(vm) else "",
        }


def list_templates():
    users = {}
    for vm in sorted(names(DISKS_DIR, ".qcow2")):
        _, backing = image_info(DISKS_DIR / f"{vm}.qcow2")
        if backing:
            users.setdefault(backing.resolve(), []).append(vm)
    for file, (name, aliases) in distinct(TEMPLATES_DIR, ".qcow2").items():
        yield {
            "NAME": name,
            "ALIASES": ",".join(aliases),
            "SIZE": image_info(file)[0],
            "USED": allocated(file),
            "MACHINES": ",".join(users.get(file, [])),
        }


def list_iso():
    for file, (name, aliases) in distinct(ISO_DIR, ".iso").items():
        yield {"NAME": name, "ALIASES": ",".join(aliases), "SIZE": human(file.stat().st_size)}


def list_cloud_init():
    sources = names(USER_DATA_DIR, ".yaml")
    seeds = {p.parent.name for p in SEEDS_DIR.glob("*/user-data")}
    for vm in sorted(sources | seeds):
        yield {
            "NAME": vm,
            "USER-DATA": "yes" if vm in sources else "",
            "SEED": seed_status(vm),
            "DISK": "yes" if (DISKS_DIR / f"{vm}.qcow2").is_file() else "",
        }


# What can be listed: rows as dictionaries, and where they come from
LISTS = {
    "machines": (list_machines, DISKS_DIR),
    "templates": (list_templates, TEMPLATES_DIR),
    "iso": (list_iso, ISO_DIR),
    "cloud-init": (list_cloud_init, USER_DATA_DIR),
}


def list_command(opts):
    function, directory = LISTS[opts.what]
    rows = list(function())
    if not rows:
        info(f"Nothing in {directory}")
        return
    table = [list(rows[0]), *([value or "-" for value in row.values()] for row in rows)]
    widths = [max(map(len, column)) for column in zip(*table, strict=True)]
    for line in table:
        cells = (cell.ljust(width) for cell, width in zip(line, widths, strict=True))
        print("  ".join(cells).rstrip())


def copy_config(source):
    """The text of a configuration file, comments included, without its MAC address."""
    try:
        text = source.read_text()
        qvm = tomllib.loads(text).get("qvm", {})
    except OSError as e:
        raise Error(f"{source}: {e.strerror}") from e
    except tomllib.TOMLDecodeError as e:
        raise Error(f"{source}: {e}") from e
    if "mac" in qvm:
        text = re.sub(r"^(\s*mac\s*=)", r"# \1", text, flags=re.MULTILINE)
        info("mac is commented out: two VMs with the same address cannot share the bridge")
    if qvm.get("disks"):
        info(f"disks are the same as in {source}: a disk serves one running VM at a time")
    return text


def new_command(opts):
    vm = opts.vm
    # Also a host name, a file name and a systemd instance
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", vm):
        raise Error(f"Not a host name (lowercase letters, digits, dashes): {vm}")
    config, default = CONFIGS_DIR / f"{vm}.toml", CONFIGS_DIR / "default.toml"
    if config.exists():
        raise Error(f"Already exists: {config}")
    if opts.source:
        text = copy_config(CONFIGS_DIR / f"{opts.source}.toml")
    elif default.exists():
        text = copy_config(default)
    else:
        text = SKELETON.format(vm=vm)
    CONFIGS_DIR.mkdir(parents=True, exist_ok=True)
    config.write_text(text)
    print(config)
    if vm != "default" and not (DISKS_DIR / f"{vm}.qcow2").exists():
        info(f"No disk yet: qvm create -b TEMPLATE {vm}")
    if opts.edit:
        editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
        try:
            os.execvp(editor[0], [*editor, str(config)])
        except FileNotFoundError as e:
            raise Error(f"Editor not found: {editor[0]}") from e


def add_parser(commands):
    parser = commands.add_parser(
        "config", help="list machines, templates, etc. and create configuration files"
    )
    commands = parser.add_subparsers(metavar="COMMAND", required=True)

    ls = commands.add_parser(
        "list",
        aliases=["ls"],
        help="list machines (default), templates, iso or cloud-init",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
machines    SIZE is what the VM sees, USED what the disk takes on the host.
            CLOUD-INIT: see SEED below. A machine without a disk only has a configuration.
templates   images in QVM_DATA_DIR/templates, and the machines based on them.
iso         images in QVM_DATA_DIR/iso.
cloud-init  SEED is `ready`, `outdated` (user-data changed since) or `not built`:
            `qvm localds VM` builds it. Mind that the next boot of the VM
            is then a first boot for cloud-init, which applies everything again.
""",
    )
    ls.add_argument("what", nargs="?", choices=LISTS, default="machines")
    ls.set_defaults(function=list_command)

    new = commands.add_parser(
        "new",
        help="create the configuration file of a VM",
        description="Create QVM_CONFIG_DIR/machines/VM.toml and print its path."
        " It is a copy of default.toml in the same directory if you made one"
        " (`qvm config new default`), else a commented skeleton.",
    )
    new.add_argument("vm", metavar="VM", help="VM name")
    new.add_argument(
        "--from", dest="source", metavar="OTHER", help="copy the configuration of another VM"
    )
    new.add_argument("-e", "--edit", action="store_true", help="open the file in $EDITOR")
    new.set_defaults(function=new_command)
