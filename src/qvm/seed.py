"""cloud-init seeds, and qvm localds.

https://docs.cloud-init.io/en/latest/reference/datasources/nocloud.html
"""

import random
import re

from qvm.common import SEEDS_DIR, USER_DATA_DIR, Error, info


def render(vm):
    """The user-data of a VM, or None. Only QVM_HOST is replaced:
    other $VARIABLES (e.g. in runcmd) are for the guest."""
    source = USER_DATA_DIR / f"{vm}.yaml"
    if not source.is_file():
        return None
    return re.sub(rb"\$(QVM_HOST\b|\{QVM_HOST\})", vm.encode(), source.read_bytes())


def seed_status(vm):
    """State of the seed, compared to the user-data it is generated from."""
    user_data, seed = render(vm), SEEDS_DIR / vm / "user-data"
    if not seed.is_file():
        return "" if user_data is None else "not built"
    return "ready" if user_data in (None, seed.read_bytes()) else "outdated"


def build_seed(vm):
    """Generate the seed directory of a VM from its user-data."""
    user_data = render(vm)
    if user_data is None:
        raise Error(f"no such file: {USER_DATA_DIR / vm}.yaml")
    seed = SEEDS_DIR / vm
    seed.mkdir(parents=True, exist_ok=True)
    (seed / "user-data").write_bytes(user_data)
    # A new instance-id makes cloud-init treat the next boot as a first boot
    (seed / "meta-data").write_text(
        f"instance-id: qvm-{vm}-{random.randrange(2**32):08x}\nlocal-hostname: {vm}\n"
    )
    return seed


def localds_command(opts):
    info(f"Created datasource: {build_seed(opts.vm)}")


def add_parser(commands):
    parser = commands.add_parser(
        "localds",
        help="generate the cloud-init seed of a VM",
        description="Generate the cloud-init NoCloud seed of a VM, QVM_DATA_DIR/localds/VM,"
        " from QVM_CONFIG_DIR/user-data/VM.yaml, where ${QVM_HOST} is replaced by VM."
        " cloud-init will treat the next boot as a first boot.",
    )
    parser.add_argument("vm", metavar="VM", help="VM name")
    parser.set_defaults(function=localds_command)
