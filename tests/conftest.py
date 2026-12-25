import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest


@dataclass
class Qvm:
    """Run the qvm command on throwaway directories."""

    data: Path
    config: Path
    runtime: Path

    @property
    def env(self):
        return os.environ | {
            "QVM_DATA_DIR": str(self.data),
            "QVM_CONFIG_DIR": str(self.config),
            "QVM_RUNTIME_DIR": str(self.runtime),
        }

    def __call__(self, *args, ok=True, **env):
        """The completed process. Fails the test if the exit status is not as expected."""
        command = [sys.executable, "-m", "qvm", *map(str, args)]
        r = subprocess.run(command, env=self.env | env, capture_output=True, text=True, check=False)
        assert (r.returncode == 0) == ok, r
        assert "Traceback" not in r.stderr, r.stderr
        return r

    def disk(self, vm):
        return self.data / "machines" / f"{vm}.qcow2"

    def toml(self, vm):
        return self.config / "machines" / f"{vm}.toml"

    def image(self, path, size="10G"):
        """A real qcow2 image"""
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", path, size], check=True)


@pytest.fixture
def qvm(tmp_path):
    qvm = Qvm(tmp_path / "data", tmp_path / "config", tmp_path / "run")
    for directory in ("machines", "templates", "iso", "localds"):
        (qvm.data / directory).mkdir(parents=True)
    for directory in ("machines", "user-data"):
        (qvm.config / directory).mkdir(parents=True)
    qvm.runtime.mkdir()
    return qvm
