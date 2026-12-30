# QVM

I started the QVM project with two objectives:
1. Educational: learn to run networked QEMU virtual machines on my Fedora linux host
2. Practical: conveniently spin up local Kubernetes clusters that I can use for experiments and debugging

Think of it as a very targeted and simple virt-manager.
The documentation should keep its educational flavor: explain each layer, show the plain commands.

## Design

### Network (host side, root)
- The `qvm0` bridge (`10.42.0.1/24`) is a shared L2 network for the VMs.
  It is defined in a NetworkManager keyfile, `config/qvm0.nmconnection`, not brought up at boot:
  `nmcli connection up qvm0` / `down`.
  The manual way (`ip`, `resolvectl`), for hosts without NetworkManager, is documented in `docs/net.org`.
- `dnsmasq` (`config/dnsmasq.conf`) assigns IPs to VMs and registers their host names in `qvm0.lan`.
- NAT and filtering live in their own nftables table, `inet qvm0` (`config/qvm0.nft`):
  VMs reach the internet, not private networks (LAN) nor VPNs. Tested in network namespaces (`tests/test_nft.py`).
  `qvm-nat.service` loads it and turns on IPv4 forwarding (never off, like Docker or libvirt).
- `qvm-dns.service` and `qvm-nat.service` follow the bridge: wanted by and bound to
  `sys-subsystem-net-devices-qvm0.device`.

### Virtual machines (user side, unprivileged)
- A single `qvm` command: `qvm create` (qcow2 overlay of a base image), `qvm localds` (cloud-init NoCloud seed),
  `qvm run` (starts qemu; MAC derived from the VM name),
  `qvm start` (starts `qvm-machine@VM.service`, waits until QEMU answers, or the guest's sshd with `--wait`),
  `qvm stop` (clean shutdown: ACPI power button, through QMP),
  `qvm config` (`list` machines, templates, ISOs, cloud-init seeds; `new` creates `machines/VM.toml`, user-data
  and seed; `rm` removes a VM and all its files).
  Models used by `new`: `config/default.toml`, `config/user-data/default.yaml`, linked from `src/qvm/defaults/`
  (so that they are packaged), overridden by `default.toml` / `default.yaml` in `QVM_CONFIG_DIR`.
  Python package in `src/qvm` (stdlib only, Python >= 3.11 for `tomllib`, lint: `ruff`), installed with `uv tool install`.
  Tests: `uv run pytest`, with a real guest if `QVM_TEST_IMAGE` is set (`tests/test_guest.py`).
  Each module has an `add_parser()`, called by `cli.py`; directories are defined in `common.py`.
- Data in `QVM_DATA_DIR` (default `~/.local/share/qvm`): `templates/`, `machines/`, `localds/VM/`, `iso/`.
  QMP sockets (`VM.qmp`) and pid files (`qvm run -d`) in `QVM_RUNTIME_DIR` (default `$XDG_RUNTIME_DIR/qvm`).
  The seed directory is attached as a VFAT disk by QEMU's `vvfat` driver: no image, no root.
- Configuration in `QVM_CONFIG_DIR` (default `~/.config/qvm`):
  `user-data/VM.yaml`, `machines/VM.toml` (see `docs/machine.example.toml`), `ssh/`.
  `[qvm]` (schema: the `Machine` dataclass in `machine.py`, which also generates the command line options)
  and `[qemu]` (QEMU options passed as they are; a list repeats an option, `true` is a flag;
  it wins over `[qvm]` and the command line).
- User units: `qvm-machine@VM.service` (`ExecStop=` runs `qvm stop`),
  `qvm-cluster@NAME.target` (by convention, VMs `NAME-0`, `NAME-1`, `NAME-2`).
- VMs join the bridge through the setuid `qemu-bridge-helper` (`allow qvm0` in `/etc/qemu/bridge.conf`).

### RHEL-specific considerations
To have RHEL systems close to the machines I maintain at work, without needing to bother with system registration,
RHEL packages are mounted as CDs in the VMs (see `config/user-data/rhel.example.yaml`).

### Installation
The Makefile should be idiomatic and respect established practices (no `sudo` inside recipes, `DESTDIR` support).
- `sudo make install`: host network. Configuration in `/etc/opt/qvm`, unit files in `/etc/opt/qvm/systemd`,
  enabled with `systemctl` (which links them into `/etc/systemd/system`).
- `make install-helpers`: the `qvm` command in `~/.local/bin`, user units.

### My host
Fedora Atomic (Sericea): `/opt` is a symlink to `/var/opt`, extra packages (qemu) are layered with `rpm-ostree`.

## Roadmap
- Manage VMs with `systemd --user`:
  a readiness probe on VM startup that checks that `sshd` is up.
  Typical workflow:
  ```
  nmcli connection up qvm0
  systemctl --user start qvm-machine@workbox.service
  systemctl --user start k8s.target      # a group of VMs
  ssh workbox
  ```
- A drop-in SSH configuration: all qvm-related SSH config and keys in `~/.config/qvm/ssh`,
  included from `~/.ssh/config`, instead of my hand-edited block:
  ```
  Host 10.42.0.* *.qvm0.lan *.qvm0 jmp cp wk1 wk2 r0 r1 r2
       StrictHostKeyChecking no
       UserKnownHostsFile /dev/null
       IdentityFile ~/.config/qvm/ssh/id_ed25519
       User root
       LogLevel QUIET
  ```
- Polish the documentation for open source publication, and facilitate re-use.

Later features:
- Support multiple separate bridges
- Integrate `bootc`, to learn this technology and build my VM images from Containerfiles
- Mount host directories (and later even devices) in the VMs
- An example of how to install RKE2 on a freshly spun up cluster using pyinfra
- Support alternatives to cloud-init (e.g. Ignition)
