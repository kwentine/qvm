"""qvm config rm: remove VMs and all their files."""

import shutil
import sys
import tomllib

from qvm import qmp
from qvm.common import CONFIGS_DIR, DISKS_DIR, SEEDS_DIR, USER_DATA_DIR, Error, info
from qvm.images import allocated, image_info, names


def present(path):
    return path.exists() or path.is_symlink()  # a dangling link is there too


def check(vms):
    """Refuse what cannot be undone by creating the VM again."""
    for vm in vms:
        # Such names lead to other directories: "" is the one of all the seeds
        if vm in ("", ".", "..") or "/" in vm:
            raise Error(f"Not a VM name: {vm!r}")
        if qmp.is_running(vm):
            raise Error(f"{vm} is running: qvm stop {vm}")
    disks = {(DISKS_DIR / f"{vm}.qcow2").resolve(): vm for vm in vms}
    for other in sorted(names(DISKS_DIR, ".qcow2") - set(vms)):
        _, backing = image_info(DISKS_DIR / f"{other}.qcow2")
        if backing and backing.resolve() in disks:
            raise Error(f"The disk of {disks[backing.resolve()]} is the template of {other}")


def files_of(vm, vms):
    """The files to remove, and notes about what is left in place."""
    paths, notes = [], []
    config = CONFIGS_DIR / f"{vm}.toml"
    user_data = USER_DATA_DIR / f"{vm}.yaml"
    for path in (DISKS_DIR / f"{vm}.qcow2", config, user_data, SEEDS_DIR / vm):
        if present(path):
            paths.append(path)
    # Links to this user-data, made by `qvm config new --user-data`
    if user_data in paths and not user_data.is_symlink():
        links = [p for p in USER_DATA_DIR.glob("*.yaml") if p.is_symlink() and p.stem not in vms]
        users = sorted(p.stem for p in links if p.resolve() == user_data.resolve())
        if users:
            paths.remove(user_data)
            notes.append(f"{user_data}: used by {', '.join(users)}")
    if config in paths:
        try:
            disks = tomllib.loads(config.read_text()).get("qvm", {}).get("disks", [])
        except (OSError, ValueError):  # unreadable or invalid: it can be removed all the same
            disks = []
        notes += [f"{disk}: extra disk" for disk in disks]
    return paths, notes


def describe(path):
    if path.is_symlink():
        return f"{path} (only the link to {path.readlink()})"
    if path.is_dir():
        return f"{path}/"
    return f"{path} ({allocated(path)})" if path.suffix == ".qcow2" else str(path)


def confirmed():
    print("Remove? [y/N] ", end="", file=sys.stderr, flush=True)
    try:
        return input().strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print(file=sys.stderr)
        return False


def remove(path):
    # rmtree refuses links, and does not follow those it finds inside
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def rm_command(opts):
    vms = list(dict.fromkeys(opts.vms))
    check(vms)
    paths, notes = [], []
    for vm in vms:
        vm_paths, vm_notes = files_of(vm, vms)
        if not vm_paths:
            raise Error(f"No such VM: {vm}")
        paths += vm_paths
        notes += vm_notes
    if not opts.yes:
        print("To be removed:", *(f"  {describe(path)}" for path in paths), sep="\n")
        if notes:
            print("Kept:", *(f"  {note}" for note in notes), sep="\n")
        sys.stdout.flush()
        if not confirmed():
            raise Error("Nothing removed")
        check(vms)  # one may have been started in the meantime
    for path in paths:
        try:
            remove(path)
        except OSError as e:
            raise Error(f"{path}: {e.strerror}") from e
    info(f"Removed {', '.join(vms)}")


def add_parser(commands):
    parser = commands.add_parser(
        "rm",
        help="remove VMs and all their files",
        description="Remove the disk, configuration file, user-data and cloud-init seed of VMs,"
        " after confirmation. Templates, ISO images and extra disks are kept.",
    )
    parser.add_argument("vms", metavar="VM", nargs="+", help="VM name")
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    parser.set_defaults(function=rm_command)
