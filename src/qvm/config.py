"""qvm config: list what qvm knows about. See new.py and rm.py for the other commands."""

import argparse

from qvm import new, qmp, rm
from qvm.common import (
    CONFIGS_DIR,
    DISKS_DIR,
    ISO_DIR,
    SEEDS_DIR,
    TEMPLATES_DIR,
    USER_DATA_DIR,
    info,
)
from qvm.images import allocated, distinct, human, image_info, names, template_name
from qvm.seed import seed_status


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
    sources = names(USER_DATA_DIR, ".yaml") - {"default"}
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


def add_parser(commands):
    parser = commands.add_parser(
        "config", help="list machines, templates, etc., create and remove machines"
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

    new.add_parser(commands)
    rm.add_parser(commands)
