# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The N3IWUE's default config has to match what the blueprint deploys.

The UE attaches only if its key material, DNN and slice are those of a
subscriber in the Core's values file. The two files are edited separately, and
a mismatch only shows up as a UE that does not get a PDU session.
"""

import os
import re

import jinja2
import yaml

ROOT = os.path.join(os.path.dirname(__file__), "..")


def read(path):
    with open(os.path.join(ROOT, path)) as f:
        return f.read()


def blueprint():
    return yaml.safe_load(read("vars/main-n3iwf.yml"))


def ue_config():
    server = blueprint()["n3iwue"]["servers"][0]
    text = jinja2.Environment(undefined=jinja2.StrictUndefined).from_string(read(server["conf_file"])).render(
        imsi=server["imsi"], ue_ip="172.20.0.3", ue_iface="ens785f1np1",
        n3iwf_ip="172.20.0.2", n3iwf_inner_ip="192.168.150.1")
    return yaml.safe_load(text)["configuration"]["N3UEInformation"]


def core_value(key):
    """The first `key: "value"` of the subscriber section of the values file."""
    values = read(blueprint()["core"]["values_file"])
    return re.search(r'^\s*(?:- )?%s:\s*"?([0-9a-fA-F]+)"?' % re.escape(key), values, re.M).group(1)


def test_imsi_is_a_subscriber_of_the_core():
    ue = ue_config()["IMSI"]
    imsi = ue["PLMNID"]["MCC"] + ue["PLMNID"]["MNC"] + ue["MSIN"]
    assert imsi == blueprint()["n3iwue"]["servers"][0]["imsi"]
    assert core_value("ueId-start") <= imsi <= core_value("ueId-end")
    assert '- "%s"' % imsi in read(blueprint()["core"]["values_file"])  # member of the device group
    assert ue["PLMNID"]["MCC"] + ue["PLMNID"]["MNC"] == core_value("plmnId")


def test_key_material_is_that_of_the_core():
    security = ue_config()["Security"]
    assert security["K"] == core_value("key")
    assert security["OPC"] == core_value("opc")


def test_core_sqn_is_in_the_range_the_ue_accepts():
    """N3IWUE rejects a SQN that is not newer, or whose SEQ is 2^28 ahead."""
    ue_seq = int(ue_config()["Security"]["SQN"], 16) >> 5
    core_seq = int(core_value("sequenceNumber"), 16) >> 5
    assert 0 < core_seq - ue_seq < 2**28


def test_slice_is_that_of_the_core_and_of_the_n3iwf():
    ue = ue_config()["SmPolicy"][0]["SNSSAI"]
    assert int(ue["SST"], 16) == int(core_value("sst"))
    assert ue["SD"] == core_value("sd")
    n3iwf = read(blueprint()["n3iwf"]["servers"][0]["conf_file"])
    assert re.search(r"\bsd: %s\b" % ue["SD"], n3iwf)


def test_address_of_the_ue_is_not_set_underneath_the_blueprint():
    """The blueprint is merged over these files, so an address in them would stay
    in effect when the blueprint leaves `ue_ip` out to have it detected."""
    for path in ("deps/n3iwf/vars/main.yml", "deps/n3iwf/roles/n3iwue/defaults/main.yml"):
        for server in yaml.safe_load(read(path))["n3iwue"]["servers"].values():
            assert "ue_ip" not in server, path


def test_healthcheck_looks_at_the_route_of_the_session():
    """`ip addr show vrf X` lists every address of the host, so it is always healthy."""
    tasks = yaml.safe_load(read("deps/n3iwf/roles/n3iwue/tasks/start.yml"))
    (check,) = [t["community.docker.docker_container"]["healthcheck"]["test"][1] for t in tasks
                if "healthcheck" in t.get("community.docker.docker_container", {})]
    assert "route show vrf vrf-pdu-1 default" in check
    assert "addr show" not in check
