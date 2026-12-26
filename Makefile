# Install the host networking setup and the qvm command
#
# Host network (as root): NetworkManager bridge profile, dnsmasq and NAT systemd units.
#   sudo make install
#   sudo make uninstall
#
# The qvm command into ~/.local/bin (a Python package, installed with uv),
# user units qvm-machine@.service and qvm-cluster@.target into ~/.local/share/systemd/user.
#   make install-helpers
#   make uninstall-helpers
#
# With DESTDIR set, files are only copied: no services enabled, no qvm command (package it with `uv build`).

SHELL := /usr/bin/bash

DESTDIR ?=
sysconfdir ?= /etc/opt/qvm
unitdir ?= $(sysconfdir)/systemd
nmconndir ?= /etc/NetworkManager/system-connections
qemu_bridge_conf ?= /etc/qemu/bridge.conf
# qvm-machine@.service runs %h/.local/bin/qvm: keep in sync
userbindir ?= $(HOME)/.local/bin
userunitdir ?= $(HOME)/.local/share/systemd/user

INSTALL ?= install
INSTALL_DATA ?= $(INSTALL) -m 0644
UV ?= uv

CONFIG_FILES := dnsmasq.conf qvm0.nft
UNITS := qvm-dns.service qvm-nat.service
USER_UNITS := qvm-machine@.service qvm-cluster@.target

.PHONY: install install-files install-config install-units install-bridge post-install uninstall \
	install-helpers uninstall-helpers

install: install-files $(if $(DESTDIR),,post-install)

install-files: install-config install-units install-bridge

install-config:
# qvm0.d: local firewall settings, included by qvm0.nft
	$(INSTALL) -d $(DESTDIR)$(sysconfdir) $(DESTDIR)$(sysconfdir)/qvm0.d
	$(INSTALL_DATA) $(addprefix config/,$(CONFIG_FILES)) $(DESTDIR)$(sysconfdir)

install-units:
	$(INSTALL) -d $(DESTDIR)$(unitdir)
	$(INSTALL_DATA) $(addprefix systemd/,$(UNITS)) $(DESTDIR)$(unitdir)

# NetworkManager ignores keyfiles readable by others
install-bridge:
	$(INSTALL) -D -m 0600 config/qvm0.nmconnection $(DESTDIR)$(nmconndir)/qvm0.nmconnection

post-install:
# Let qemu-bridge-helper plug unprivileged VMs into qvm0
	grep -qsx 'allow qvm0' $(qemu_bridge_conf) || echo 'allow qvm0' >>$(qemu_bridge_conf)
	systemctl --quiet enable $(addprefix $(unitdir)/,$(UNITS))
	nmcli connection reload
	@echo "Start the network: nmcli connection up qvm0"
	@echo "Install the qvm command, without sudo: make install-helpers"

uninstall:
	$(if $(DESTDIR),,-nmcli connection down qvm0)
	$(if $(DESTDIR),,-systemctl disable --now $(UNITS))
	$(RM) $(addprefix $(DESTDIR)$(unitdir)/,$(UNITS))
	$(RM) $(addprefix $(DESTDIR)$(sysconfdir)/,$(CONFIG_FILES))
	$(RM) $(DESTDIR)$(nmconndir)/qvm0.nmconnection
	$(if $(DESTDIR),,-nmcli connection reload)
	$(if $(DESTDIR),,sed -i '/^allow qvm0$$/d' $(qemu_bridge_conf))
# Not removed if you have files there
	-rmdir $(DESTDIR)$(unitdir) $(DESTDIR)$(sysconfdir)/qvm0.d $(DESTDIR)$(sysconfdir)

install-helpers:
	$(if $(DESTDIR),,@test "$$(id -u)" != 0 || { echo "$@: run without sudo" >&2; exit 1; })
# --reinstall: build again even if the version did not change
	$(if $(DESTDIR),,UV_TOOL_BIN_DIR=$(userbindir) $(UV) tool install --reinstall .)
	$(INSTALL) -d $(DESTDIR)$(userunitdir)
	$(INSTALL_DATA) $(addprefix systemd/,$(USER_UNITS)) $(DESTDIR)$(userunitdir)
	$(if $(DESTDIR),,systemctl --user daemon-reload)

uninstall-helpers:
	$(if $(DESTDIR),,-UV_TOOL_BIN_DIR=$(userbindir) $(UV) tool uninstall qvm)
	$(RM) $(addprefix $(DESTDIR)$(userunitdir)/,$(USER_UNITS))
	$(if $(DESTDIR),,systemctl --user daemon-reload)
