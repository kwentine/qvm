"""config/qvm0.nft, with real packets between network namespaces. No root needed:
`unshare` makes us root of a namespace of our own, the host's network is not involved.

       vm 10.42.0.10 ── qvm0 ─┐
                              ├─ router (the host) ─┬─ lan  192.168.1.10
                              │                     ├─ net  203.0.113.10, the internet
                              │                     └─ vpn0 198.51.100.10, public address
"""

import shutil
import subprocess
from pathlib import Path

import pytest

RULES = Path(__file__).parent.parent / "config/qvm0.nft"
LOCAL = "/etc/opt/qvm/qvm0.d"
UNSHARE = ["unshare", "--user", "--map-root-user", "--net", "--mount"]
# Own process namespace too: the servers die with its first process
UNSHARE += ["--pid", "--fork", "--kill-child"]

SETUP = """
set -e
mount -t tmpfs tmpfs /run
ip link set lo up
ip link add qvm0 type bridge
ip addr add 10.42.0.1/24 dev qvm0
ip link set qvm0 up
# Like `ip netns exec`, which also wants to mount /sys: refused in a container
inside() { ns=$1; shift; nsenter --net=/run/netns/$ns "$@"; }
host() {  # NAME ADDRESS GATEWAY [BRIDGE]
  ip netns add $1
  ip link add $1 type veth peer name eth0 netns $1
  if [ -n "$4" ]; then ip link set $1 master $4; else ip addr add $3/24 dev $1; fi
  ip link set $1 up
  inside $1 ip link set lo up
  inside $1 ip addr add $2/24 dev eth0
  inside $1 ip link set eth0 up
  inside $1 ip route add default via $3
}
host vm 10.42.0.10 10.42.0.1 qvm0
host vm2 10.42.0.11 10.42.0.1 qvm0
host lan 192.168.1.10 192.168.1.1
host net 203.0.113.10 203.0.113.1
host vpn0 198.51.100.10 198.51.100.1
nft -f - < "$RULES"
nft -f - < "$RULES"  # loading twice must not fail nor duplicate rules
serve() {
  "$@" python3 -c '
import socket
s = socket.create_server(("", 80))
while True:
    c, peer = s.accept()
    c.sendall(peer[0].encode())
    c.close()
' >/dev/null 2>&1 &
}
serve env  # the host itself
for ns in vm vm2 lan net vpn0; do serve inside $ns; done
connect() {  # FROM ADDRESS: how the server sees the client, or the error
  inside $1 python3 -c '
import socket, sys
try:
    print(socket.create_connection((sys.argv[1], 80), timeout=1).recv(99).decode())
except OSError as e:
    print(type(e).__name__, e.strerror or e)
' $2
}
for i in $(seq 50); do case "$(connect vm2 10.42.0.10)$(connect vm 10.42.0.11)" in *Error*) sleep .1;; *) break;; esac; done
"""


def namespaces(script, tmp_path):
    # Not the local settings of the machine running the tests
    text = RULES.read_text()
    assert text.count(f'include "{LOCAL}/') == 1
    rules = tmp_path / "qvm0.nft"
    rules.write_text(text.replace(LOCAL, f"{tmp_path}/qvm0.d"))
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}
    result = subprocess.run(
        [*UNSHARE, "sh", "-c", SETUP.replace('"$RULES"', str(rules)) + script],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result
    return result.stdout.splitlines()


def unavailable():
    if missing := [c for c in ("unshare", "nsenter", "ip", "nft") if not shutil.which(c)]:
        return f"{', '.join(missing)} not found"
    probe = "nft list ruleset && grep -q 1 /proc/sys/net/ipv4/ip_forward"
    r = subprocess.run([*UNSHARE, "sh", "-c", probe], capture_output=True, text=True, check=False)
    return f"no network namespace with IP forwarding here: {r.stderr}" if r.returncode else None


pytestmark = pytest.mark.skipif(bool(unavailable()), reason=str(unavailable()))


def test_default_rules(tmp_path):
    script = """
    connect vm 10.42.0.1
    connect vm 10.42.0.11
    connect vm 203.0.113.10
    connect vm 198.51.100.10
    connect vm 192.168.1.10
    connect lan 10.42.0.10
    """
    assert namespaces(script, tmp_path) == [
        "10.42.0.10",  # the host, for DNS: input hook, not forward
        "10.42.0.10",  # between VMs
        "203.0.113.1",  # the internet, masqueraded
        "198.51.100.1",  # no VPN interface is declared
        "OSError No route to host",  # the LAN: refused at once, not after a timeout
        "TimeoutError timed out",  # nobody comes in, nor learns that there is something
    ]


def test_local_settings(tmp_path):
    local = tmp_path / "qvm0.d/local.nft"
    local.parent.mkdir()
    local.write_text(
        """
        add element inet qvm0 vpn_interfaces { "vpn0", "absent" }
        insert rule inet qvm0 FORWARD iifname "qvm0" ip daddr 192.168.1.10 tcp dport 80 accept
        """
    )
    script = f"""
    connect vm 198.51.100.10
    connect vm 192.168.1.10
    connect vm 203.0.113.10
    rm {local}
    nft -f {tmp_path}/qvm0.nft
    connect vm 198.51.100.10
    connect vm 192.168.1.10
    """
    assert namespaces(script, tmp_path) == [
        "OSError No route to host",
        "192.168.1.1",
        "203.0.113.1",
        "198.51.100.1",  # settings removed: nothing is left of them after a reload
        "OSError No route to host",
    ]
