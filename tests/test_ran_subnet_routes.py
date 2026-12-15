# SPDX-FileCopyrightText: 2026-present Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The UPF values templates route downlink to every listed gNB network.

The bess-upf chart turns `config.upf.ran.subnet` into one route via the access
gateway and every `config.upf.routes` entry into another. BESS only sends
GTP-U to a gNB it has an access-side route for, so each network listed in
`core.networks.<access>.ran_subnet` past the first must reach `routes`.
Rendering only the UPF block keeps this a pure test of the templates' Jinja.
"""

import copy
import os
import re
import sys

import jinja2
import pytest
import yaml

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "deps", "common", "roles", "preflight", "filter_plugins"))

from upf_networks import resolve_upf_networks  # noqa: E402

TEMPLATES = [
    ("deps/5gc/roles/core/templates/sdcore-5g-values.yaml", ("omec-user-plane", "config", "upf")),
    ("deps/5gc/roles/upf/templates/upf-5g-values.yaml", ("config", "upf")),
    ("deps/4gc/roles/core/templates/radio-4g-values.yaml", ("omec-user-plane", "config", "upf")),
]
HOST = {"ansible_default_ipv4": {"address": "10.10.1.10"}, "ansible_host": "10.10.1.10"}


def upf_block(path):
    """The template's routes/ran lines, from `routes:` to the end of `ran.subnet`."""
    text = open(os.path.join(ROOT, path)).read()
    m = re.search(r"^( *)routes:\n.*?^ *ran:\n *subnet: .*?\n", text, re.M | re.S)
    assert m, "%s: no routes/ran block" % path
    indent = len(m.group(1))
    return "\n".join(line[indent:] if line.strip() and not line.startswith("{") else line
                     for line in m.group(0).splitlines())


def render(path, ran_subnet):
    core = {"networks": {"access": {"gateway": "10.10.1.1", "subnet": "10.10.1.0/24", "ran_subnet": ran_subnet}},
            "upf": {"instances": {"default": {"access": {"ip": "10.10.1.3"}}}}}
    upf = resolve_upf_networks(copy.deepcopy(core), "eno1")["instances"]["default"]
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    env.tests["match"] = lambda value, pattern: re.match(pattern, value) is not None  # Ansible's `match` test
    return yaml.safe_load(env.from_string(upf_block(path)).render(upf=upf, **HOST))


@pytest.mark.parametrize("path", [t[0] for t in TEMPLATES])
def test_single_ran_subnet_renders_as_before(path):
    out = render(path, "10.20.5.0/24")
    assert out["ran"]["subnet"] == "10.20.5.0/24"
    assert out["routes"] == [{"to": "10.10.1.10", "via": "169.254.1.1"}]


@pytest.mark.parametrize("path", [t[0] for t in TEMPLATES])
def test_each_further_ran_subnet_gets_a_route_via_the_access_gateway(path):
    out = render(path, ["10.20.5.0/24", "10.30.8.0/24", "172.20.0.0/16"])
    assert out["ran"]["subnet"] == "10.20.5.0/24"
    assert {"to": "10.30.8.0/24", "via": "10.10.1.1"} in out["routes"]
    assert {"to": "172.20.0.0/16", "via": "10.10.1.1"} in out["routes"]
    assert all(r["to"] != "10.20.5.0/24" for r in out["routes"])


@pytest.mark.parametrize("path", [t[0] for t in TEMPLATES])
def test_a_ran_subnet_behind_a_second_router_is_routed_via_that_router(path):
    out = render(path, ["10.30.8.0/24", {"subnet": "10.20.5.0/24", "gateway": "10.10.1.254"}])
    assert out["ran"]["subnet"] == "10.30.8.0/24"
    assert {"to": "10.20.5.0/24", "via": "10.10.1.254"} in out["routes"]
    assert all(r["to"] != "10.30.8.0/24" for r in out["routes"])


@pytest.mark.parametrize("path", [t[0] for t in TEMPLATES])
def test_a_first_entry_with_its_own_router_overrides_the_ran_subnet_route(path):
    # the chart routes ran.subnet via the access gateway; the routes entry
    # for the same prefix is applied after it and replaces it
    out = render(path, [{"subnet": "10.20.5.0/24", "gateway": "10.10.1.254"}, "10.30.8.0/24"])
    assert out["ran"]["subnet"] == "10.20.5.0/24"
    assert {"to": "10.20.5.0/24", "via": "10.10.1.254"} in out["routes"]
    assert {"to": "10.30.8.0/24", "via": "10.10.1.1"} in out["routes"]
