# ruff: noqa: E501
"""NET fixture (plan S4, QA 2.4 NET): network probes from named containers of the compose project.

Built once here; S5 (TC-S.35), S6, S7a and S9 only import it.

* ``tcp_connect(service, host, port)``: TCP connect attempted from INSIDE ``service`` (``docker compose exec``).
* ``dns_resolves(service, name)``: name resolution from inside ``service``.
* ``listeners(service)``: TCP ports in LISTEN state inside ``service`` (read from ``/proc/net/tcp{,6}``).
* ``probe_from_network(network, host, port)``: a listener probe from an ad hoc container attached to one compose
  network (``edge``, ``worker_net``, ...). ``network_exists`` tells whether the project created that network.

Probes run with Python inside the service container; for images without Python (the postgres images) the connect probe
falls back to busybox ``nc``.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from tests.fixtures.plugins.base import Stack

_CONNECT = (
    "import socket,sys\n"
    "h,p=sys.argv[1],int(sys.argv[2])\n"
    "s=socket.socket(); s.settimeout(float(sys.argv[3]))\n"
    "try:\n    s.connect((h,p)); print('open')\n"
    "except OSError as e:\n    print('blocked:'+type(e).__name__)\n"
)
_RESOLVE = (
    "import socket,sys\n"
    "try:\n    socket.getaddrinfo(sys.argv[1],None); print('resolves')\n"
    "except OSError:\n    print('no-resolve')\n"
)
_LISTENERS = (
    "import json,ipaddress\n"
    "ports=set()\n"
    "for f in ('/proc/net/tcp','/proc/net/tcp6'):\n"
    "    try: lines=open(f).read().splitlines()[1:]\n"
    "    except OSError: continue\n"
    "    for l in lines:\n"
    "        parts=l.split()\n"
    "        if parts[3]!='0A': continue\n"
    "        addr, port = parts[1].rsplit(':',1)\n"
    "        if len(addr)==8:\n"
    "            ip = ipaddress.IPv4Address(int(addr,16).to_bytes(4,'big')[::-1])\n"
    "        else:\n"
    "            raw=bytes.fromhex(addr)\n"
    "            ip = ipaddress.IPv6Address(b''.join(raw[i:i+4][::-1] for i in range(0,16,4)))\n"
    "        if str(ip) in ('127.0.0.11','fd00::11'): continue\n"  # docker embedded DNS, not an app listener\n"
    "        ports.add(int(port,16))\n"
    "print(json.dumps(sorted(ports)))\n"
)


class Net:
    def __init__(self, stack: Stack) -> None:
        self.stack = stack

    def _py(self, service: str, code: str, *args: str) -> subprocess.CompletedProcess[str]:
        return self.stack.run("exec", "-T", service, "python", "-c", code, *args, check=False, timeout=60)

    def tcp_connect(self, service: str, host: str, port: int, timeout: float = 3.0) -> bool:
        proc = self._py(service, _CONNECT, host, str(port), str(timeout))
        if proc.returncode == 0:
            return proc.stdout.strip() == "open"
        # no python in the image (postgres): busybox nc
        nc = self.stack.run("exec", "-T", service, "nc", "-z", "-w", str(max(1, int(timeout))), host, str(port),
                            check=False, timeout=60)
        return nc.returncode == 0

    def dns_resolves(self, service: str, name: str) -> bool:
        proc = self._py(service, _RESOLVE, name)
        return proc.returncode == 0 and proc.stdout.strip() == "resolves"

    def listeners(self, service: str) -> list[int]:
        proc = self._py(service, _LISTENERS)
        if proc.returncode != 0:
            raise RuntimeError(f"cannot read listeners of {service}: {proc.stderr[-500:]}")
        return json.loads(proc.stdout.strip().splitlines()[-1])

    # --- ad hoc probes from a chosen compose network -------------------------------------------------
    def network_name(self, network: str) -> str:
        return f"{self.stack.project}_{network}"

    def network_exists(self, network: str) -> bool:
        proc = subprocess.run(["docker", "network", "inspect", self.network_name(network)], capture_output=True)
        return proc.returncode == 0

    def _probe_image(self) -> str:
        out = self.stack.run("images", "tap", "--format", "json", check=False).stdout.strip()
        for line in out.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            rows: list[dict[str, Any]] = row if isinstance(row, list) else [row]
            for r in rows:
                repo, tag = r.get("Repository"), r.get("Tag")
                if repo and tag:
                    return f"{repo}:{tag}"
        return "python:3.12-slim"

    def probe_from_network(self, network: str, host: str, port: int, timeout: float = 3.0) -> bool:
        """TCP connect to ``host:port`` from a throwaway container attached to the compose network ``network``."""
        if not self.network_exists(network):
            raise LookupError(f"network {network!r} does not exist in project {self.stack.project}")
        proc = subprocess.run(
            ["docker", "run", "--rm", "--network", self.network_name(network), "--entrypoint", "python",
             self._probe_image(), "-c", _CONNECT, host, str(port), str(timeout)],
            capture_output=True, text=True, timeout=90)
        return proc.returncode == 0 and proc.stdout.strip() == "open"

    # --- compose inspection --------------------------------------------------------------------------
    def service_config(self, service: str) -> dict[str, Any]:
        """The resolved compose definition of ``service`` (``docker compose config --format json``)."""
        out = self.stack.run("config", "--format", "json").stdout
        return json.loads(out)["services"][service]


@pytest.fixture
def net(stack: Stack) -> Net:
    return Net(stack)
