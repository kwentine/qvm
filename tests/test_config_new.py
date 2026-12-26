"""qvm config new"""

import tomllib
from dataclasses import asdict
from pathlib import Path

import pytest

from qvm import new
from qvm.machine import Machine
from qvm.run import QEMU_DEFAULTS

REPO = Path(__file__).parent.parent
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey0 me@host"
VARIABLE = "${QVM_SSH_PUBLIC_KEY}"


@pytest.fixture
def key(qvm):
    path = qvm.config / "ssh/id_ed25519.pub"
    path.parent.mkdir()
    path.write_text(f"{KEY}\n")
    return path


def user_data(qvm, vm):
    return qvm.config / f"user-data/{vm}.yaml"


def seed(qvm, vm):
    return qvm.data / f"localds/{vm}/user-data"


def created(qvm):
    """All the files below the data and configuration directories"""
    return {p for d in (qvm.data, qvm.config) for p in d.rglob("*") if not p.is_dir()}


def test_default_toml_has_the_defaults_of_run():
    default = tomllib.loads((REPO / "config/default.toml").read_text())
    machine = asdict(Machine())
    assert machine.pop("mac") == ""  # derived from the name: only a comment
    assert default == {"qvm": machine, "qemu": QEMU_DEFAULTS}


def test_new(qvm, key):
    qvm.disk("node").touch()
    before = qvm("run", "-n", "node").stdout
    r = qvm("config", "new", "node")
    paths = [qvm.toml("node"), user_data(qvm, "node"), qvm.data / "localds/node"]
    assert r.stdout.splitlines() == [str(path) for path in paths]
    # The configuration file changes nothing, the seed is attached
    seed_option = f"file.driver=vvfat,file.dir={qvm.data}/localds/node,file.label=CIDATA"
    after = qvm("run", "-n", "node").stdout
    assert after.replace(f" -drive if=virtio,format=raw,read-only=on,{seed_option}", "") == before
    assert "first boot" in r.stderr


def test_default_user_data(qvm, key):
    qvm("config", "new", "node")
    text = user_data(qvm, "node").read_text()
    assert text.startswith("#cloud-config\n")
    settings = [line for line in text.splitlines() if not line.startswith("#")]
    assert f'  - "{KEY}"' in settings
    assert f'    ssh_authorized_keys: ["{KEY}"]' in settings
    assert VARIABLE not in "".join(settings)
    assert seed(qvm, "node").read_text() == text


def test_ssh_public_key_file(qvm, key, tmp_path):
    other = tmp_path / "other.pub"
    other.write_text("ssh-rsa AAAAB3Other")
    qvm("config", "new", "node", "--ssh-public-key-file", other)
    assert "ssh-rsa AAAAB3Other" in seed(qvm, "node").read_text()
    assert KEY not in seed(qvm, "node").read_text()


def test_ssh_key_is_needed(qvm, tmp_path):
    before = created(qvm)
    assert "ssh-keygen" in qvm("config", "new", "node", ok=False).stderr
    assert created(qvm) == before


def test_several_ssh_keys(qvm, key):
    key.with_name("other.pub").write_text(KEY)
    r = qvm("config", "new", "node", ok=False)
    assert "id_ed25519.pub, other.pub" in r.stderr


@pytest.mark.parametrize(
    "text",
    [
        "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk\n-----END OPENSSH PRIVATE KEY-----\n",
        "",
        f"{KEY}\n{KEY}\n",
        f'{KEY}"\nruncmd: [reboot]\n#',
    ],
)
def test_not_a_public_key(qvm, tmp_path, text):
    before = created(qvm)
    (tmp_path / "key").write_text(text)
    r = qvm("config", "new", "node", "--ssh-public-key-file", tmp_path / "key", ok=False)
    assert "Not an SSH public key" in r.stderr
    assert created(qvm) == before


@pytest.mark.parametrize("by", ["name", "file name", "path"])
def test_user_data_of_the_directory_is_linked(qvm, by):
    rhel = user_data(qvm, "rhel")
    rhel.write_text("host: $QVM_HOST")
    argument = {"name": "rhel", "file name": "rhel.yaml", "path": rhel}[by]
    qvm("config", "new", "node", "--user-data", argument)
    assert user_data(qvm, "node").readlink() == Path("rhel.yaml")
    assert seed(qvm, "node").read_text() == "host: node"


def test_user_data_elsewhere_is_copied(qvm, key, tmp_path):
    (tmp_path / "mine").write_text(f'key: "{VARIABLE}"')
    qvm("config", "new", "node", "--user-data", tmp_path / "mine")
    assert not user_data(qvm, "node").is_symlink()
    assert user_data(qvm, "node").read_text() == f'key: "{KEY}"'


def test_user_data_errors(qvm, key):
    user_data(qvm, "plain").write_text("a: b")
    user_data(qvm, "template").write_text(f"a: {VARIABLE}")
    before = created(qvm)
    new = ("config", "new", "node", "--user-data")
    assert "no such file: nope" in qvm(*new, "nope", ok=False).stderr
    assert "cannot be shared" in qvm(*new, "template", ok=False).stderr
    r = qvm(*new, "plain", "--ssh-public-key-file", key, ok=False)
    assert "there is no" in r.stderr
    assert created(qvm) == before


def test_existing_user_data_and_seed_are_kept(qvm):
    user_data(qvm, "node").write_text("mine")
    qvm("localds", "node")
    meta_data = seed(qvm, "node").with_name("meta-data").read_text()
    assert "Already exists" in qvm("config", "new", "node", "--user-data", "x", ok=False).stderr
    assert "Kept as it is" in qvm("config", "new", "node").stderr
    assert user_data(qvm, "node").read_text() == "mine"
    assert seed(qvm, "node").with_name("meta-data").read_text() == meta_data


def test_never_overwrites(qvm):
    qvm.toml("node").write_text("precious")
    assert "Already exists" in qvm("config", "new", "node", ok=False).stderr
    assert qvm.toml("node").read_text() == "precious"


@pytest.mark.parametrize("name", ["../x", "a_b", "Node", "-x", "x-", "a.b", "", "x" * 64])
def test_name_must_be_a_host_name(qvm, name):
    assert "Not a host name" in qvm("config", "new", "--", name, ok=False).stderr


def test_from(qvm, key):
    text = '# comment\n[qvm]\ncpus = 2\nmac = "52:54:00:00:00:01"\ndisks = ["/d.raw"]\n'
    qvm.toml("node").write_text(text)
    r = qvm("config", "new", "copy", "--from", "node")
    assert qvm.toml("copy").read_text() == text.replace("mac =", "# mac =")
    assert "mac is commented out" in r.stderr
    assert "disks are the same" in r.stderr
    assert "qvm create" in r.stderr  # no disk yet


@pytest.mark.parametrize("text", [None, "[bad"])
def test_from_missing_or_invalid(qvm, key, text):
    if text:
        qvm.toml("node").write_text(text)
    assert "node.toml: " in qvm("config", "new", "copy", "--from", "node", ok=False).stderr
    assert not qvm.toml("copy").exists()


def test_your_defaults_are_the_models(qvm):
    r = qvm("config", "new", "default")
    toml, yaml = qvm.toml("default"), user_data(qvm, "default")
    assert r.stdout.splitlines() == [str(toml), str(yaml)]
    assert toml.read_text() == (REPO / "config/default.toml").read_text()
    assert yaml.read_text() == (REPO / "config/user-data/default.yaml").read_text()
    toml.write_text("[qvm]\ncpus = 1\n")
    yaml.write_text("a: b\n")
    assert "Already exist" in qvm("config", "new", "default", ok=False).stderr
    qvm("config", "new", "node")
    assert qvm.toml("node").read_text() == "[qvm]\ncpus = 1\n"
    assert seed(qvm, "node").read_text() == "a: b\n"


def test_edit(qvm, key):
    qvm.toml("default").write_text("[qvm]\ncpus = 1\n")
    qvm("config", "new", "node", "--edit", VISUAL="", EDITOR="sed -i s/1/3/")
    assert qvm.toml("node").read_text() == "[qvm]\ncpus = 3\n"


def test_edit_missing_editor(qvm, key):
    assert "Editor not found" in qvm("config", "new", "x", "-e", ok=False, VISUAL="/nope").stderr


@pytest.mark.parametrize(
    ("text", "keymap"),
    [
        ("KEYMAP=se\n", "se"),
        ('# KEYMAP=fr\nFONT=eurlatgr\nKEYMAP="de-latin1-nodeadkeys"\n', "de-latin1-nodeadkeys"),
        ("KEYMAP='us'", "us"),
        ("KEYMAP=\n", None),
        ('KEYMAP=""\n', None),
        ("FONT=eurlatgr\nKEYMAP_TOGGLE=fr\n", None),
        (None, None),
    ],
)
def test_keymap_of_the_host(tmp_path, monkeypatch, text, keymap):
    monkeypatch.setattr(new, "VCONSOLE", tmp_path / "vconsole.conf")
    if text is not None:
        new.VCONSOLE.write_text(text)
    assert new.host_keymap() == keymap
    template = f"# doc: {new.KEYMAP_VARIABLE}\na: b\nkeymap: {new.KEYMAP_VARIABLE}\nc: d"
    line = f"keymap: {keymap}\n" if keymap else ""
    assert new.fill(template) == f"# doc: {new.KEYMAP_VARIABLE}\na: b\n{line}c: d"
