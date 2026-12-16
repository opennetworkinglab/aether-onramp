# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Guards on the healthcheck that tells whether the N3IWF serves IKE.

The container shares the host's network, so /proc/net/udp also lists the sockets
of other processes. Only a socket whose *local* address is n3iwf_ip:500 is the
N3IWF's; a UDP client of that endpoint has it as its remote address.

The test runs the command of the healthcheck against samples of /proc/net/udp,
so it needs `grep` but no Docker or N3IWF.
"""

import os
import subprocess

import jinja2
import pytest
import yaml

START = os.path.join(
    os.path.dirname(__file__), "..", "deps", "n3iwf", "roles", "n3iwf", "tasks", "start.yml"
)

HEADER = "   sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"
# n3iwf_ip is 172.20.0.2; the kernel prints addresses as little-endian hex.
LISTENER = " 6737: 020014AC:01F4 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000\n"
WIDE_SLOT = "16737: 020014AC:01F4 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000\n"
CLIENT = " 7256: 030014AC:E240 020014AC:01F4 01 00000000:00000000 00:00000000 00000000     0\n"
OTHER_PORT = " 7257: 020014AC:1194 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000\n"
OTHER_IP = " 7258: 030014AC:01F4 00000000:0000 07 00000000:00000000 00:00000000 00000000     0\n"


def healthcheck_command():
    with open(START) as f:
        tasks = yaml.safe_load(f)
    (task,) = [t for t in tasks if "community.docker.docker_container" in t]
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    ike_socket = env.from_string(task["vars"]["ike_socket"]).render(
        n3iwf={"servers": {0: {"n3iwf_ip": "172.20.0.2"}}}, server_index=0
    )
    kind, *argv = task["community.docker.docker_container"]["healthcheck"]["test"]
    assert kind == "CMD"
    return [env.from_string(arg).render(ike_socket=ike_socket) for arg in argv]


@pytest.mark.parametrize(
    "sockets, healthy",
    [
        (LISTENER, True),
        (WIDE_SLOT, True),
        (CLIENT + LISTENER, True),
        (CLIENT, False),
        (OTHER_PORT, False),
        (OTHER_IP, False),
        ("", False),
    ],
    ids=["listener", "wide-slot", "client-and-listener", "client-only", "other-port", "other-ip", "none"],
)
def test_only_a_listener_on_the_ike_endpoint_is_healthy(tmp_path, sockets, healthy):
    proc_net_udp = tmp_path / "udp"
    proc_net_udp.write_text(HEADER + sockets)
    *argv, path = healthcheck_command()
    assert path == "/proc/net/udp"
    result = subprocess.run(argv + [str(proc_net_udp)])
    assert result.returncode == (0 if healthy else 1)
