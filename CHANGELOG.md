# Changelog

Notable changes to this project, for its users.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!-- One line per item: GitHub release notes turn line breaks into <br>. -->

## [Unreleased]

## [0.1.0] - 2026-12-30

First release: networked QEMU virtual machines on a Linux host, with plain and documented tools.

### Added

- **Network**: a shared `qvm0` bridge managed by NetworkManager, with DHCP and DNS (`VM.qvm0.lan`) served by dnsmasq.
- **Firewall**: a dedicated nftables table. VMs reach the internet, the host and each other, but not private networks nor the VPNs you list.
- **systemd units** for DNS and NAT, which follow the bridge up and down.
- `qvm create`: create a VM disk, as an overlay of a template image.
- `qvm config new`, `list` and `rm`: manage VM configurations, and list disks, templates, ISO images and cloud-init datasources.
- `qvm localds`: generate a cloud-init datasource from user-data, without building an image.
- `qvm run`: boot a VM as an unprivileged user. Settings come from a TOML file or the command line, and any QEMU option can be passed through.
- `qvm start`: start VMs as systemd user services, and show why if one fails. With `--wait`, return once their SSH servers answer.
- `qvm stop`: shut a VM down cleanly, with the ACPI power button.
- **Clusters**: `qvm-cluster@NAME.target` starts and stops the VMs `NAME-0`, `NAME-1` and `NAME-2` together.

### Known limitations

- A single bridge, with a fixed IPv4 subnet: `10.42.0.0/24`.
