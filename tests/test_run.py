"""qvm run, in dry run: the QEMU command line."""

import re
import shlex
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).parent.parent / "config/machine.example.toml"


@pytest.fixture
def argv(qvm):
    """The QEMU arguments of VM `node`, as a list of (option, value)."""
    qvm.disk("node").touch()

    def argv(*args, toml=None, vm="node"):
        if toml is not None:
            qvm.toml("node").write_text(toml)
        r = qvm("run", "-n", *args, *([vm] if vm else []))
        argv.stderr = r.stderr
        words = shlex.split(r.stdout.splitlines()[-1])
        assert words[0] == "qemu-system-x86_64"
        options = []
        for word in words[1:]:
            if word.startswith("-"):
                options.append((word, None))
            else:
                assert options[-1][1] is None, words
                options[-1] = (options[-1][0], word)
        return options

    return argv


def values(options, name):
    return [value for option, value in options if option == name]


def drive(path, disk_format):
    return f"file={path},format={disk_format},if=virtio"


def seed(path):
    vvfat = f"file.driver=vvfat,file.dir={path},file.label=CIDATA"
    return f"if=virtio,format=raw,read-only=on,{vvfat}"


def test_defaults(qvm, argv):
    assert argv() == [
        ("-name", "node"),
        ("-smp", "4"),
        ("-m", "8G"),
        ("-accel", "kvm"),
        ("-cpu", "host"),
        ("-serial", "mon:pty"),
        ("-display", "none"),
        ("-drive", drive(qvm.disk("node"), "qcow2")),
        # sha256("node"): must not change, the DHCP leases depend on it
        ("-nic", "bridge,br=qvm0,model=virtio,mac=52:54:00:54:5e:a5"),
        ("-qmp", f"unix:{qvm.runtime}/node.qmp,server=on,wait=off"),
    ]


def test_prints_mkdir(qvm):
    qvm.disk("node").touch()
    assert qvm("run", "-n", "node").stdout.startswith(f"mkdir -p {qvm.runtime}\n")


def test_daemonize(qvm, argv):
    options = argv("--daemonize")
    assert ("-daemonize", None) in options
    assert ("-pidfile", f"{qvm.runtime}/node.pid") in options


def test_user_net(argv):
    (nic,) = values(argv("--user-net"), "-nic")
    port = re.fullmatch(r"user,model=virtio,hostfwd=tcp::(\d+)-:22", nic)[1]
    assert 2200 <= int(port) < 2300
    assert f"SSH host port: {port}" in argv.stderr


@pytest.mark.skipif(Path("/sys/class/net/qvm0").exists(), reason="the bridge is up")
def test_bridge_down(qvm):
    qvm.disk("node").touch()
    assert "Bridge qvm0 is down" in qvm("run", "node", ok=False).stderr


# [qvm]


def test_qvm_table(argv):
    toml = '[qvm]\ncpus = 2\nmemory = "4G"\nmac = "52:54:00:12:34:56"\n'
    options = argv(toml=toml)
    assert values(options, "-smp") == ["2"]
    assert values(options, "-m") == ["4G"]
    assert values(options, "-nic")[0].endswith("mac=52:54:00:12:34:56")


def test_command_line_wins_over_qvm_table(argv):
    toml = '[qvm]\ncpus = 2\nmemory = "4G"\n'
    options = argv("--cpus", "1", "--memory=1G", "--mac", "52:54:00:00:00:01", toml=toml)
    assert values(options, "-smp") == ["1"]
    assert values(options, "-m") == ["1G"]
    assert values(options, "-nic")[0].endswith("mac=52:54:00:00:00:01")


def test_cdrom(qvm, argv):
    iso = qvm.data / "iso/dvd.iso"
    iso.touch()
    assert values(argv(toml='[qvm]\ncdrom = "dvd"\n'), "-cdrom") == [str(iso)]
    assert values(argv(toml=f'[qvm]\ncdrom = "{iso}"\n'), "-cdrom") == [str(iso)]
    assert values(argv("--cdrom", "dvd", toml=""), "-cdrom") == [str(iso)]


def test_disks(qvm, argv, tmp_path):
    raw, qcow2 = tmp_path / "a.raw", tmp_path / "b.qcow2"
    raw.touch()
    qcow2.touch()
    boot = drive(qvm.disk("node"), "qcow2")  # first: /dev/vda
    toml = f'[qvm]\ndisks = ["{raw}", "{qcow2}"]\n'
    assert values(argv(toml=toml), "-drive") == [boot, drive(raw, "raw"), drive(qcow2, "qcow2")]
    assert values(argv(f"--disks={qcow2}"), "-drive") == [boot, drive(qcow2, "qcow2")]
    assert values(argv("--disks="), "-drive") == [boot]


@pytest.mark.parametrize(
    ("toml", "error"),
    [
        ("[qvm]\nsmp = 2\n", "unknown [qvm] smp"),
        ("smp = 2\n", "unknown smp"),
        ("[qemu\n", "ERROR:"),
        ('[qvm]\ncpus = "2"\n', "integer"),
        ("[qvm]\ncpus = true\n", "integer"),
        ('[qvm]\ndisks = "a"\n', "list"),
        # A bare name is a path, not looked up in machines/
        ('[qvm]\ndisks = ["node.qcow2"]\n', "Disk file not found: node.qcow2"),
        ('[qvm]\ncdrom = "nope"\n', "iso/nope.iso"),
        ("[qemu]\nvga = 2\n", 'vga = "2"'),
        ("[qemu]\nvga = [2]\n", "list of strings"),
    ],
)
def test_bad_configuration(qvm, toml, error):
    qvm.disk("node").touch()
    qvm.toml("node").write_text(toml)
    assert error in qvm("run", "-n", "node", ok=False).stderr


# [qemu]


def test_qemu_table_adds_options_after_the_disks(argv):
    toml = '[qemu]\ndevice = ["virtio-rng-pci", "virtio-balloon"]\nno-reboot = true\nvga = "std"\n'
    assert argv(toml=toml)[-4:] == [
        ("-device", "virtio-rng-pci"),
        ("-device", "virtio-balloon"),
        ("-no-reboot", None),
        ("-vga", "std"),
    ]


def test_qemu_table_replaces_defaults(argv):
    options = argv(toml='[qemu]\ndisplay = "gtk"\nserial = false\nname = "x,debug-threads=on"\n')
    assert values(options, "-display") == ["gtk"]
    assert values(options, "-serial") == []
    assert values(options, "-name") == ["x,debug-threads=on"]


def test_qemu_table_wins_and_says_so(argv):
    toml = '[qvm]\ncpus = 2\ncdrom = "nope"\n[qemu]\nsmp = "cores=3"\nm = "2G"\ncdrom = "/x.iso"\n'
    options = argv("--memory", "1G", toml=toml)
    assert values(options, "-smp") == ["cores=3"]
    assert values(options, "-m") == ["2G"]
    assert values(options, "-cdrom") == ["/x.iso"]
    assert "[qemu] smp overrides cpus" in argv.stderr
    assert "[qemu] m overrides memory" in argv.stderr


def test_qemu_table_over_a_default_is_silent(argv):
    argv(toml='[qemu]\nsmp = "3"\n')
    assert argv.stderr == ""


def test_qemu_table_cannot_replace_the_control_socket(argv):
    assert len(values(argv(toml='[qemu]\nqmp = "unix:/x"\n'), "-qmp")) == 2


def test_example_configuration(qvm, argv):
    (qvm.data / "iso/dvd.iso").touch()
    options = argv("--config", EXAMPLE, "--cdrom=dvd", "--disks=")
    assert ("-no-reboot", None) in options
    assert values(options, "-display") == ["gtk"]


# Paths


def test_default_seed(qvm, argv):
    (qvm.data / "localds/node").mkdir()
    assert values(argv(), "-drive")[-1] == seed(qvm.data / "localds/node")


def test_other_seed(qvm, argv, tmp_path):
    (qvm.data / "localds/node").mkdir()
    (tmp_path / "seed").mkdir()
    drives = values(argv("--cloud-init", tmp_path / "seed"), "-drive")
    assert drives == [drive(qvm.disk("node"), "qcow2"), seed(tmp_path / "seed")]


def test_other_disk(qvm, argv, tmp_path):
    other = tmp_path / "other.qcow2"
    other.touch()
    (qvm.data / "localds/other").mkdir()
    options = argv("--disk", other, vm=None)
    assert values(options, "-name") == ["other"]
    assert values(options, "-drive") == [drive(other, "qcow2")]  # no guessed seed
    assert values(argv("--disk", other), "-name") == ["node"]


def test_other_configuration(argv, tmp_path):
    (tmp_path / "c.toml").write_text("[qvm]\ncpus = 3\n")
    options = argv("--config", tmp_path / "c.toml", toml='[qvm]\ncpus = 2\nmemory = "1G"\n')
    assert (values(options, "-smp"), values(options, "-m")) == (["3"], ["8G"])


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["nodisk"], "machines/nodisk.qcow2"),
        ([], "VM is required"),
        (["--disk", "node.qcow2"], "Disk file not found: node.qcow2"),
        (["--config", "/nope.toml", "node"], "/nope.toml"),
        (["--cloud-init", "/nope", "node"], "Not a directory: /nope"),
        (["--cpus", "two", "node"], "invalid int value"),
    ],
)
def test_bad_command_line(qvm, args, error):
    qvm.disk("node").touch()
    assert error in qvm("run", "-n", *args, ok=False).stderr
