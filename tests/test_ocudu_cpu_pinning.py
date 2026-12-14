# SPDX-FileCopyrightText: 2026-present Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the `ocudu_cpu_pinning` filter.

Run with `pytest tests/` from the repository root. The filter is a pure
function of `isolated_cpus`, the `cpu_pinning` overrides and the host's
sibling map, so none of this needs a host or Ansible's runtime.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "deps", "ocudu", "roles", "gNB", "filter_plugins"))

from ansible.errors import AnsibleFilterError  # noqa: E402
from cpu_pinning import cpulist_compact, cpulist_expand, ocudu_cpu_pinning, parse_siblings  # noqa: E402


def smt_siblings(cpus, offset):
    """Sibling lines for an Intel-style layout where CPU n pairs with n+offset."""
    lines = []
    for c in cpus:
        pair = sorted({c, c + offset if c < offset else c - offset})
        lines.append(f"{c} {pair[0]},{pair[1]}")
    return "\n".join(lines)


def fails(*args, fragment):
    with pytest.raises(AnsibleFilterError) as info:
        ocudu_cpu_pinning(*args)
    assert fragment in str(info.value)


# --- CPU list parsing -------------------------------------------------------

@pytest.mark.parametrize("text, cpus", [
    ("3-23", list(range(3, 24))),
    ("5", [5]),
    (5, [5]),
    ("28-33,84-89", list(range(28, 34)) + list(range(84, 90))),
    ("9,7,8,7", [7, 8, 9]),
    (" 1-2, 4 ", [1, 2, 4]),
])
def test_expand(text, cpus):
    assert cpulist_expand(text) == cpus


@pytest.mark.parametrize("text", ["", "a-b", "5-3", "-1", "3-", "1,,2", "3-99999", None, True, [3, 4]])
def test_expand_rejects(text):
    with pytest.raises(AnsibleFilterError):
        cpulist_expand(text)


@pytest.mark.parametrize("cpus, text", [
    ([5, 6, 7, 9], "5-7,9"),
    ([4], "4"),
    ([], ""),
    ([30, 28, 29, 84], "28-30,84"),
])
def test_compact(cpus, text):
    assert cpulist_compact(cpus) == text


def test_parse_siblings_ignores_noise():
    assert parse_siblings("5 5,61\n\ngarbage\n61 5,61\n7 7\n") == {5: {61}, 61: {5}, 7: set()}


# --- the layout the role used before keeps working --------------------------

def test_contiguous_range_matches_previous_layout():
    r = ocudu_cpu_pinning("3-23")
    assert r == {"pinned": True, "cpuset": "3-23", "timing_cpu": 3, "txrx_cpus": "4", "main_pool_cpus": "5-23"}


def test_three_cpus_is_the_floor():
    r = ocudu_cpu_pinning("4-6")
    assert (r["timing_cpu"], r["txrx_cpus"], r["main_pool_cpus"]) == (4, "5", "6")


@pytest.mark.parametrize("isolated", ["5", "5-6", "4,9"])
def test_too_few_cpus_is_unpinned_with_reason(isolated):
    r = ocudu_cpu_pinning(isolated)
    assert r["pinned"] is False
    assert "at least 3" in r["reason"]
    assert r["cpuset"] == cpulist_compact(cpulist_expand(isolated))


# --- CPU lists the old `a-b` split could not handle -------------------------

def test_split_list_is_pinned():
    # Whole physical cores on socket 1 of a 2x28-core host: both hyperthreads.
    r = ocudu_cpu_pinning("28-33,84-89")
    assert r["pinned"] is True
    assert r["cpuset"] == "28-33,84-89"
    assert r["timing_cpu"] == 28
    assert r["txrx_cpus"] == "29"


def test_split_list_keeps_fronthaul_siblings_out_of_the_pool():
    isolated = list(range(28, 34)) + list(range(84, 90))
    r = ocudu_cpu_pinning("28-33,84-89", None, smt_siblings(isolated, 56))
    assert r["timing_cpu"] == 28
    assert r["txrx_cpus"] == "29"
    # 84 and 85 share physical cores with 28 and 29, so they stay idle.
    assert r["main_pool_cpus"] == "30-33,86-89"


def test_txrx_avoids_the_timing_threads_sibling():
    # Linux enumerates some hosts with siblings adjacent: 4,5 share a core.
    sibs = "\n".join(f"{c} {c - c % 2},{c - c % 2 + 1}" for c in range(4, 12))
    r = ocudu_cpu_pinning("4-11", None, sibs)
    assert r["timing_cpu"] == 4
    assert r["txrx_cpus"] == "6"
    assert r["main_pool_cpus"] == "8-11"


def test_siblings_fall_back_into_the_pool_when_nothing_else_is_left():
    # Two physical cores, four threads: the pool would otherwise be empty.
    r = ocudu_cpu_pinning("4,5,60,61", None, smt_siblings([4, 5, 60, 61], 56))
    assert (r["timing_cpu"], r["txrx_cpus"]) == (4, "5")
    assert r["main_pool_cpus"] == "60-61"


def test_siblings_outside_isolated_cpus_do_not_matter():
    r = ocudu_cpu_pinning("5-9", None, smt_siblings(range(5, 10), 56))
    assert (r["timing_cpu"], r["txrx_cpus"], r["main_pool_cpus"]) == (5, "6", "7-9")


# --- overrides --------------------------------------------------------------

def test_full_override():
    r = ocudu_cpu_pinning("4-13", {"ofh_timing_cpu": 4, "ofh_txrx_cpu": "5", "du_high_cpus": "6-13"})
    assert (r["timing_cpu"], r["txrx_cpus"], r["main_pool_cpus"]) == (4, "5", "6-13")


def test_partial_override_derives_the_rest():
    r = ocudu_cpu_pinning("4-13", {"ofh_timing_cpu": 10})
    assert (r["timing_cpu"], r["txrx_cpus"], r["main_pool_cpus"]) == (10, "4", "5-9,11-13")


def test_override_pool_leaves_unlisted_cpus_unused():
    r = ocudu_cpu_pinning("4-13", {"du_high_cpus": "8-9"})
    assert (r["timing_cpu"], r["txrx_cpus"], r["main_pool_cpus"]) == (4, "5", "8-9")


def test_derived_fronthaul_threads_avoid_the_overridden_pools_siblings():
    # Adjacent siblings: 6/7 and 8/9 share cores with the given pool, so
    # timing and TX/RX go to 4 and 10 rather than 4 and 7.
    sibs = "\n".join(f"{c} {c - c % 2},{c - c % 2 + 1}" for c in range(4, 12))
    r = ocudu_cpu_pinning("4-11", {"du_high_cpus": "6,8"}, sibs)
    assert (r["timing_cpu"], r["txrx_cpus"], r["main_pool_cpus"]) == (4, "10", "6,8")


def test_override_outside_isolated_rejected():
    fails("4-13", {"ofh_timing_cpu": 2}, fragment="not in isolated_cpus")


def test_override_sharing_rejected():
    fails("4-13", {"ofh_txrx_cpu": "5", "du_high_cpus": "5-13"}, fragment="share CPU 5")


def test_override_timing_must_be_one_cpu():
    fails("4-13", {"ofh_timing_cpu": "4-5"}, fragment="exactly one CPU")


def test_override_unknown_key_rejected():
    fails("4-13", {"timing_cpu": 4}, fragment="unknown key")


def test_override_leaving_nothing_for_a_role_rejected():
    fails("4-5", {"ofh_timing_cpu": 4, "ofh_txrx_cpu": "5"}, fragment="du_high_cpus")


def test_empty_override_values_are_ignored():
    r = ocudu_cpu_pinning("3-23", {"ofh_timing_cpu": None, "du_high_cpus": ""})
    assert (r["timing_cpu"], r["txrx_cpus"], r["main_pool_cpus"]) == (3, "4", "5-23")


def test_bad_isolated_cpus_rejected():
    fails("3-", fragment="isolated_cpus")
