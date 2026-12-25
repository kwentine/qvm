"""qvm config new"""

import re
import tomllib
from dataclasses import asdict

import pytest

from qvm.config import SKELETON
from qvm.machine import Machine


def test_skeleton_has_the_keys_and_defaults_of_machine():
    uncommented = re.sub(r"(?m)^# (\w+ = )", r"\1", SKELETON.format(vm="node"))
    assert tomllib.loads(uncommented)["qvm"] == asdict(Machine())


def test_skeleton_changes_nothing(qvm):
    qvm.disk("node").touch()
    before = qvm("run", "-n", "node").stdout
    r = qvm("config", "new", "node")
    assert (r.stdout, r.stderr) == (f"{qvm.toml('node')}\n", "")
    assert qvm("run", "-n", "node").stdout == before


def test_never_overwrites(qvm):
    qvm.toml("node").write_text("precious")
    assert "Already exists" in qvm("config", "new", "node", ok=False).stderr
    assert qvm.toml("node").read_text() == "precious"


@pytest.mark.parametrize("name", ["../x", "a_b", "Node", "-x", "x-", "a.b", "", "x" * 64])
def test_name_must_be_a_host_name(qvm, name):
    assert "Not a host name" in qvm("config", "new", "--", name, ok=False).stderr


def test_from(qvm):
    text = '# comment\n[qvm]\ncpus = 2\nmac = "52:54:00:00:00:01"\ndisks = ["/d.raw"]\n'
    qvm.toml("node").write_text(text)
    r = qvm("config", "new", "copy", "--from", "node")
    assert qvm.toml("copy").read_text() == text.replace("mac =", "# mac =")
    assert "mac is commented out" in r.stderr
    assert "disks are the same" in r.stderr
    assert "qvm create" in r.stderr  # no disk yet


@pytest.mark.parametrize("text", [None, "[bad"])
def test_from_missing_or_invalid(qvm, text):
    if text:
        qvm.toml("node").write_text(text)
    assert "node.toml: " in qvm("config", "new", "copy", "--from", "node", ok=False).stderr
    assert not qvm.toml("copy").exists()


def test_default_is_the_model(qvm):
    assert "qvm create" not in qvm("config", "new", "default").stderr
    qvm.toml("default").write_text("[qvm]\ncpus = 1\n")
    qvm("config", "new", "node")
    assert qvm.toml("node").read_text() == "[qvm]\ncpus = 1\n"


def test_edit(qvm):
    qvm.toml("default").write_text("[qvm]\ncpus = 1\n")
    qvm("config", "new", "node", "--edit", VISUAL="", EDITOR="sed -i s/1/3/")
    assert qvm.toml("node").read_text() == "[qvm]\ncpus = 3\n"


def test_edit_missing_editor(qvm):
    assert "Editor not found" in qvm("config", "new", "x", "-e", ok=False, VISUAL="/nope").stderr
