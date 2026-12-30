"""Directories and messages, shared by all the commands."""

import os
import sys
from pathlib import Path


def qvm_dir(var, xdg_var, xdg_default):
    """$VAR, or qvm in the XDG base directory."""
    if value := os.environ.get(var):
        return Path(value)
    return Path(os.environ.get(xdg_var) or xdg_default) / "qvm"


DATA_DIR = qvm_dir("QVM_DATA_DIR", "XDG_DATA_HOME", Path.home() / ".local/share")
CONFIG_DIR = qvm_dir("QVM_CONFIG_DIR", "XDG_CONFIG_HOME", Path.home() / ".config")
# QMP sockets and pid files: on a tmpfs, emptied at logout and reboot
RUNTIME_DIR = qvm_dir("QVM_RUNTIME_DIR", "XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

DISKS_DIR = DATA_DIR / "machines"  # VM.qcow2
TEMPLATES_DIR = DATA_DIR / "templates"  # NAME.qcow2
ISO_DIR = DATA_DIR / "iso"  # NAME.iso
SEEDS_DIR = DATA_DIR / "localds"  # VM/{user-data,meta-data}
CONFIGS_DIR = CONFIG_DIR / "machines"  # VM.toml
USER_DATA_DIR = CONFIG_DIR / "user-data"  # VM.yaml


class Error(Exception):
    """Printed as ERROR: message, exit status 1."""


def info(message):
    print(f"INFO: {message}", file=sys.stderr)
