"""The qvm command."""

import argparse
import sys

from qvm import config, images, qmp, run, seed, start
from qvm.common import Error


def main():
    parser = argparse.ArgumentParser(
        prog="qvm", description="Networked QEMU virtual machines on a Linux host."
    )
    commands = parser.add_subparsers(metavar="COMMAND", required=True)
    # In the order of the workflow
    for module in (config, images, seed, run, start, qmp):
        module.add_parser(commands)
    opts = parser.parse_args()
    try:
        opts.function(opts)
    except Error as e:
        sys.exit(f"ERROR: {e}")
