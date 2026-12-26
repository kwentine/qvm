"""qvm config new: the configuration file, user-data and cloud-init seed of a VM."""

import os
import re
import shlex
import tomllib
from importlib.resources import files
from pathlib import Path

from qvm.common import CONFIG_DIR, CONFIGS_DIR, DISKS_DIR, SEEDS_DIR, USER_DATA_DIR, Error, info
from qvm.seed import build_seed

SSH_DIR = CONFIG_DIR / "ssh"
VCONSOLE = Path("/etc/vconsole.conf")
# Replaced in the user-data
SSH_KEY_VARIABLE = "${QVM_SSH_PUBLIC_KEY}"
KEYMAP_VARIABLE = "${QVM_KEYMAP}"
# TYPE BASE64 COMMENT, and nothing that would end the YAML string it is written in
SSH_PUBLIC_KEY = re.compile(r'(ssh|ecdsa|sk)-\S+ [A-Za-z0-9+/=]+( [^"\\\n]*)?')


def read(path):
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise Error(f"{path}: {getattr(e, 'strerror', None) or e}") from e


def model(directory, name):
    """Yours (default.toml, default.yaml) if there is one, else the one shipped with qvm."""
    yours = directory / name
    return read(yours) if yours.exists() else files("qvm").joinpath("defaults", name).read_text()


def copy_config(source):
    """The text of a configuration file, comments included, without its MAC address."""
    text = read(source)
    try:
        qvm = tomllib.loads(text).get("qvm", {})
    except tomllib.TOMLDecodeError as e:
        raise Error(f"{source}: {e}") from e
    if "mac" in qvm:
        text = re.sub(r"^(\s*mac\s*=)", r"# \1", text, flags=re.MULTILINE)
        info("mac is commented out: two VMs with the same address cannot share the bridge")
    if qvm.get("disks"):
        info(f"disks are the same as in {source}: a disk serves one running VM at a time")
    return text


def ssh_public_key(path):
    """The key in this file, by default the only one in QVM_CONFIG_DIR/ssh."""
    if path:
        path = Path(path).expanduser()
    else:
        keys = sorted(SSH_DIR.glob("*.pub"))
        if not keys:
            raise Error(
                f"No public key in {SSH_DIR}: use --ssh-public-key-file, or create one with"
                f" ssh-keygen -t ed25519 -f {SSH_DIR}/id_ed25519"
            )
        if len(keys) > 1:
            found = ", ".join(key.name for key in keys)
            raise Error(f"Several keys in {SSH_DIR}, use --ssh-public-key-file: {found}")
        path = keys[0]
    key = read(path).strip()
    if not SSH_PUBLIC_KEY.fullmatch(key):
        raise Error(f"Not an SSH public key: {path}")
    return key


def host_keymap():
    """The console keymap of the host, None if it is not configured. See vconsole.conf(5)."""
    try:
        text = VCONSOLE.read_text()
    except OSError:
        return None
    match = re.search(r"""^\s*KEYMAP=(["']?)([\w.-]+)\1\s*$""", text, flags=re.MULTILINE)
    return match[2] if match else None


def is_comment(line):
    return line.lstrip().startswith("#")


def variables(text):
    """The variables to replace. Those in comments are documentation."""
    used = "".join(line for line in text.splitlines() if not is_comment(line))
    return {name for name in (SSH_KEY_VARIABLE, KEYMAP_VARIABLE) if name in used}


def fill(text, key_file=None):
    """Replace the variables. A line with a variable that has no value is left out."""
    used = variables(text)
    values = {}
    if SSH_KEY_VARIABLE in used:
        values[SSH_KEY_VARIABLE] = ssh_public_key(key_file)
    if KEYMAP_VARIABLE in used:
        values[KEYMAP_VARIABLE] = host_keymap()
    lines = []
    for line in text.splitlines(keepends=True):
        if not is_comment(line):
            found = [name for name in values if name in line]
            if any(values[name] is None for name in found):
                continue
            for name in found:
                line = line.replace(name, values[name])
        lines.append(line)
    return "".join(lines)


def user_data_link(source):
    """What a link in QVM_CONFIG_DIR/user-data to this file contains, None if it is elsewhere."""
    directory = source.parent.resolve()
    if not directory.is_relative_to(USER_DATA_DIR.resolve()):
        return None
    return (directory / source.name).relative_to(USER_DATA_DIR.resolve())


def find_user_data(name):
    """A path, or a name in QVM_CONFIG_DIR/user-data."""
    path = Path(name).expanduser()
    if path.is_file():
        return path
    if (found := USER_DATA_DIR / f"{name.removesuffix('.yaml')}.yaml").is_file():
        return found
    raise Error(f"no such file: {name} (nor {found})")


def plan_user_data(opts):
    """The text of the user-data, or the target of a symbolic link (a Path)."""
    if opts.user_data:
        source = find_user_data(opts.user_data)
        text, link = read(source), user_data_link(source)
    else:
        source, link = "the default user-data", None
        text = model(USER_DATA_DIR, "default.yaml")
    used = variables(text)
    if opts.ssh_public_key_file and SSH_KEY_VARIABLE not in used:
        raise Error(f"--ssh-public-key-file: there is no {SSH_KEY_VARIABLE} in {source}")
    if link and used:
        raise Error(
            f"{source} contains {', '.join(sorted(used))}: it cannot be shared through a link"
        )
    return link or fill(text, opts.ssh_public_key_file)


def new_default():
    """Your own models for the next VMs, to edit."""
    created = 0
    for path in (CONFIGS_DIR / "default.toml", USER_DATA_DIR / "default.yaml"):
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(model(path.parent, path.name))
            print(path)
            created += 1
    if not created:
        raise Error(f"Already exist: default.toml, default.yaml in {CONFIG_DIR}")


def new_command(opts):
    vm = opts.vm
    # Also a host name, a file name and a systemd instance
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", vm):
        raise Error(f"Not a host name (lowercase letters, digits, dashes): {vm}")
    if vm == "default":
        if opts.source or opts.user_data or opts.ssh_public_key_file or opts.edit:
            raise Error("default is the model of the other VMs: it takes no option")
        return new_default()

    config, user_data = CONFIGS_DIR / f"{vm}.toml", USER_DATA_DIR / f"{vm}.yaml"
    if config.exists():
        raise Error(f"Already exists: {config}")
    # is_symlink: a dangling link does not "exist"
    keep_user_data = user_data.exists() or user_data.is_symlink()
    if keep_user_data and (opts.user_data or opts.ssh_public_key_file):
        raise Error(f"Already exists: {user_data}")

    # Everything that can fail, before writing anything
    source = CONFIGS_DIR / f"{opts.source or 'default'}.toml"
    if opts.source or source.exists():
        config_text = copy_config(source)
    else:
        config_text = model(CONFIGS_DIR, "default.toml")
    content = None if keep_user_data else plan_user_data(opts)

    CONFIGS_DIR.mkdir(parents=True, exist_ok=True)
    config.write_text(config_text)
    print(config)
    if keep_user_data:
        info(f"Kept as it is: {user_data}")
    else:
        USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Path):
            user_data.symlink_to(content)
        else:
            user_data.write_text(content)
        print(user_data)
    disk = (DISKS_DIR / f"{vm}.qcow2").exists()
    # An existing seed may have been used already: `qvm localds` rebuilds it on demand
    if not (SEEDS_DIR / vm / "user-data").exists():
        print(build_seed(vm))
        if disk:
            info(f"The next boot of {vm} will be a first boot for cloud-init")
    elif not keep_user_data:
        info(f"Kept as it is: {SEEDS_DIR / vm} (to update it: qvm localds {vm})")
    if not disk:
        info(f"No disk yet: qvm create -b TEMPLATE {vm}")
    if opts.edit:
        editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
        try:
            os.execvp(editor[0], [*editor, str(config)])
        except FileNotFoundError as e:
            raise Error(f"Editor not found: {editor[0]}") from e


def add_parser(commands):
    parser = commands.add_parser(
        "new",
        help="create the configuration of a VM",
        description="Create the configuration file, user-data and cloud-init seed of a VM,"
        " and print their paths. The first two are copies of default.toml and default.yaml:"
        " yours if you made them with `qvm config new default`, else those of qvm."
        " Existing user-data and seeds are left alone.",
    )
    parser.add_argument("vm", metavar="VM", help="VM name")
    parser.add_argument(
        "--from",
        dest="source",
        metavar="OTHER",
        help="copy the configuration file of another VM (not its user-data)",
    )
    parser.add_argument(
        "--user-data",
        metavar="FILE",
        help="use this user-data: a path, or a name in QVM_CONFIG_DIR/user-data."
        " A file of that directory is linked, any other is copied",
    )
    parser.add_argument(
        "--ssh-public-key-file",
        metavar="FILE",
        help=f"key that replaces {SSH_KEY_VARIABLE} in the user-data"
        " (default: the only *.pub in QVM_CONFIG_DIR/ssh)",
    )
    parser.add_argument("-e", "--edit", action="store_true", help="open the file in $EDITOR")
    parser.set_defaults(function=new_command)
