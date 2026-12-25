"""The configuration file of a VM, CONFIG_DIR/machines/VM.toml. Example: config/machine.example.toml"""

import tomllib
from dataclasses import dataclass, field, fields

from qvm.common import Error


@dataclass
class Machine:
    """The [qvm] table of the configuration file: its schema and defaults.
    Each key is also a command line option, which takes precedence."""

    cpus: int = field(default=4, metadata={"help": "number of CPUs"})
    memory: str = field(default="8G", metadata={"help": "RAM size"})
    cdrom: str = field(default="", metadata={"help": "ISO: a path, or a name in QVM_DATA_DIR/iso"})
    mac: str = field(default="", metadata={"help": "MAC address (default: derived from VM)"})
    disks: list[str] = field(
        default_factory=list,
        metadata={"help": "extra disks: paths, not *.qcow2 means raw"},
    )


# Description, parser of the command line value, check of the TOML value
TYPES = {
    int: ("an integer", int, lambda v: type(v) is int),
    str: ("a string", str, lambda v: isinstance(v, str)),
    list[str]: (
        "a list of strings",
        lambda s: [item for item in s.split(",") if item],  # --disks= : none
        lambda v: isinstance(v, list) and all(isinstance(i, str) for i in v),
    ),
}


def load_config(path):
    """The [qvm] and [qemu] tables of a configuration file, checked."""
    try:
        with path.open("rb") as f:
            config = tomllib.load(f)
    except OSError as e:
        raise Error(f"{path}: {e.strerror}") from e
    except tomllib.TOMLDecodeError as e:
        raise Error(f"{path}: {e}") from e

    if unknown := config.keys() - {"qvm", "qemu"}:
        raise Error(f"{path}: unknown {', '.join(sorted(unknown))}, expected [qvm] and [qemu]")
    qvm, qemu = config.get("qvm", {}), config.get("qemu", {})
    schema = {f.name: f.type for f in fields(Machine)}
    for key, value in qvm.items():
        if key not in schema:
            raise Error(f"{path}: unknown [qvm] {key}, expected one of: {', '.join(schema)}")
        description, _, valid = TYPES[schema[key]]
        if not valid(value):
            raise Error(f"{path}: [qvm] {key} must be {description}")
    for key, value in qemu.items():
        try:
            qemu_option(key, value)
        except Error as e:
            raise Error(f"{path}: {e}") from e
    return qvm, qemu


def qemu_option(key, value):
    """Command line arguments for a [qemu] entry.
    TOML keys are unique: a list is how an option appears several times.
      key = "value"         -key value
      key = ["v1", "v2"]    -key v1 -key v2
      key = true            -key               (a flag)
      key = false           nothing            (drops what qvm run would pass)
    """
    if value is True:
        return [f"-{key}"]
    if value is False:
        return []
    if isinstance(value, str):
        return [f"-{key}", value]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return [arg for item in value for arg in (f"-{key}", item)]
    raise Error(
        f'[qemu] {key}: expected a string, a list of strings, true or false: {key} = "{value}"'
    )
