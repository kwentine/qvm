"""qvm create, qvm localds, and the listings of what they made."""

import json
import re
import socket
import subprocess

import pytest

from qvm.images import human

USER_DATA = "a: ${QVM_HOST} $QVM_HOST $QVM_HOSTS ${QVM_HOST}s ${HOME} $1 é"


def table(qvm, what):
    """{name: {column: value}}, the columns being located by the header."""
    lines = qvm("config", "list", what).stdout.splitlines()
    starts = [m.start() for m in re.finditer(r"\S+", lines[0])]
    rows = [
        [line[a:b].strip() for a, b in zip(starts, [*starts[1:], None], strict=True)]
        for line in lines
    ]
    return {row[0]: dict(zip(rows[0], row, strict=True)) for row in rows[1:]}


def column(rows, name):
    return {key: row[name] for key, row in rows.items()}


def image_info(path):
    command = ["qemu-img", "info", "--output=json", path]
    return json.loads(subprocess.run(command, capture_output=True, check=True).stdout)


@pytest.fixture
def template(qvm):
    path = qvm.data / "templates/debian.qcow2"
    qvm.image(path)
    return path


def test_human():
    sizes = [0, 1023, 1536, 20 * 1024**3, 5000 * 1024**4]
    assert [human(n) for n in sizes] == ["0B", "1023B", "1.5K", "20G", "5000T"]


# create


@pytest.mark.parametrize("base", ["debian", "debian.qcow2", "link", "path"])
def test_create(qvm, template, base):
    template.with_name("link.qcow2").symlink_to(template.name)
    qvm("create", "-b", template if base == "path" else base, "node")
    info = image_info(qvm.disk("node"))
    # Relative, and the file itself rather than a link that may later point to another one
    assert info["backing-filename"] == "../templates/debian.qcow2"
    assert info["backing-filename-format"] == "qcow2"
    assert info["virtual-size"] == 10 * 1024**3


def test_create_with_size(qvm, template):
    qvm("create", "-b", "debian", "-s", "20G", "node")
    assert image_info(qvm.disk("node"))["virtual-size"] == 20 * 1024**3


def test_create_default_template(qvm):
    qvm.image(qvm.data / "templates/default.qcow2")
    qvm("create", "node")
    assert qvm.disk("node").exists()


def test_create_dry_run(qvm, template):
    r = qvm("create", "-n", "-b", "debian", "node")
    assert "qemu-img create -f qcow2 -b ../templates/debian.qcow2 -F qcow2" in r.stdout
    assert not qvm.disk("node").exists()


def test_create_never_overwrites(qvm, template):
    qvm.disk("node").write_text("precious")
    assert "Already exists" in qvm("create", "-b", "debian", "node", ok=False).stderr
    assert qvm.disk("node").read_text() == "precious"


def test_create_missing_template(qvm):
    assert "no such file" in qvm("create", "-b", "nope", "node", ok=False).stderr


# localds


def test_localds(qvm):
    (qvm.config / "user-data/node.yaml").write_text(USER_DATA)
    qvm("localds", "node")
    seed = qvm.data / "localds/node"
    assert (seed / "user-data").read_text() == "a: node node $QVM_HOSTS nodes ${HOME} $1 é"
    meta_data = (seed / "meta-data").read_text()
    assert re.fullmatch(r"instance-id: qvm-node-\w+\nlocal-hostname: node\n", meta_data)
    qvm("localds", "node")
    assert (seed / "meta-data").read_text() != meta_data


def test_localds_missing_user_data(qvm):
    assert "user-data/node.yaml" in qvm("localds", "node", ok=False).stderr


# config list


@pytest.mark.parametrize("what", ["machines", "templates", "iso", "cloud-init"])
def test_list_nothing(qvm, what):
    r = qvm("config", "list", what)
    assert (r.stdout, "Nothing in" in r.stderr) == ("", True)


def test_list_machines(qvm, template):
    qvm("create", "-b", "debian", "-s", "20G", "node")
    qvm.image(qvm.disk("alone"), "1536M")
    (qvm.data / "machines/node-data.raw").touch()  # not a machine
    for vm in ("node", "later", "default"):  # default.toml is a model
        qvm.toml(vm).touch()
    rows = table(qvm, "machines")
    assert column(rows, "SIZE") == {"alone": "1.5G", "later": "no disk", "node": "20G"}
    assert column(rows, "TEMPLATE") == {"alone": "-", "later": "-", "node": "debian"}
    assert column(rows, "CONFIG") == {"alone": "-", "later": "yes", "node": "yes"}
    assert qvm("config", "ls").stdout == qvm("config", "list", "machines").stdout


def test_list_machines_missing_template(qvm, template):
    qvm("create", "-b", "debian", "node")
    template.unlink()
    assert table(qvm, "machines")["node"]["TEMPLATE"] == "debian (missing!)"


def test_list_machines_broken_image(qvm):
    qvm.disk("broken").write_text("not an image")
    qvm.image(qvm.disk("node"))
    assert column(table(qvm, "machines"), "SIZE") == {"broken": "?", "node": "10G"}


def test_list_machines_state(qvm):
    for vm in ("dead", "live", "off"):
        qvm.toml(vm).touch()
    with socket.socket(socket.AF_UNIX) as live, socket.socket(socket.AF_UNIX) as dead:
        live.bind(str(qvm.runtime / "live.qmp"))
        live.listen(1)
        dead.bind(str(qvm.runtime / "dead.qmp"))
        # Nobody accepts: the queue fills up, which must not block
        for _ in range(4):
            states = column(table(qvm, "machines"), "STATE")
            assert states == {"dead": "-", "live": "running", "off": "-"}


def test_list_templates_links_are_aliases(qvm, template, tmp_path):
    directory = template.parent
    qvm.image(tmp_path / "far.qcow2")
    for link, target in {
        "deb": "debian.qcow2",
        "a-stable": "deb.qcow2",  # a link to a link, sorted before its target
        "dangling": "nope.qcow2",
        "far-b": tmp_path / "far.qcow2",
        "far-a": tmp_path / "far.qcow2",
    }.items():
        (directory / f"{link}.qcow2").symlink_to(target)
    for vm, base in {"node": "debian", "node-1": "deb", "other": "far-b"}.items():
        qvm("create", "-b", base, vm)
    rows = table(qvm, "templates")
    assert column(rows, "ALIASES") == {"debian": "a-stable,deb", "far-a": "far-b"}
    assert column(rows, "MACHINES") == {"debian": "node,node-1", "far-a": "other"}
    machines = column(table(qvm, "machines"), "TEMPLATE")
    assert machines == {"node": "debian", "node-1": "debian", "other": "far-a"}


def test_list_iso(qvm):
    with (qvm.data / "iso/dvd.iso").open("wb") as f:
        f.truncate(3 * 1024**2)
    (qvm.data / "iso/link.iso").symlink_to("dvd.iso")
    assert table(qvm, "iso") == {"dvd": {"NAME": "dvd", "ALIASES": "link", "SIZE": "3M"}}


def test_list_cloud_init(qvm):
    for vm in ("ready", "outdated", "unbuilt", "sourceless"):
        (qvm.config / f"user-data/{vm}.yaml").write_text(USER_DATA)
        if vm != "unbuilt":
            qvm("localds", vm)
    (qvm.config / "user-data/outdated.yaml").write_text("changed")
    (qvm.config / "user-data/sourceless.yaml").unlink()
    qvm.disk("ready").touch()
    rows = table(qvm, "cloud-init")
    assert column(rows, "SEED") == {
        "outdated": "outdated",
        "ready": "ready",
        "sourceless": "ready",
        "unbuilt": "not built",
    }
    assert [vm for vm, row in rows.items() if row["USER-DATA"] == "-"] == ["sourceless"]
    assert [vm for vm, row in rows.items() if row["DISK"] == "yes"] == ["ready"]
