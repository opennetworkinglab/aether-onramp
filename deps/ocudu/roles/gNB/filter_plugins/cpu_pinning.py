# SPDX-FileCopyrightText: 2026-present Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Resolve where the DPDK gNB's real-time threads run.

`isolated_cpus` is a Linux CPU list, the same syntax as the kernel's
`isolcpus=`: single CPUs and ranges joined by commas, such as `3-23`,
`5`, or `28-33,84-89`. The gNB container is confined to it (`cpuset_cpus`),
and three thread roles are pinned inside it:

- the Open Fronthaul timing thread, which busy-waits on one CPU of its own;
- the fronthaul TX/RX thread (DPDK lcore 1);
- the DU-high worker pool, round-robin over the remaining CPUs.

`cpu_pinning` overrides any of the three (`ofh_timing_cpu`, `ofh_txrx_cpu`,
`du_high_cpus`); whatever it leaves out is derived from the rest of the
list. Each must lie inside `isolated_cpus`, since the container cannot run
outside its cpuset, and no two roles may share a CPU.

When the host's hyperthread siblings are known, the derived layout keeps
the timing and TX/RX threads' sibling CPUs out of the DU-high pool, so a
busy worker never shares a physical core with a fronthaul thread. Those
siblings stay idle unless the pool would otherwise be empty.

Three CPUs is the least that can be pinned (one per role); measured on a
100 MHz 4T2R Benetel cell, that layout ran without late fronthaul symbols.
With fewer, the result is unpinned and the caller falls back to letting the
threads float over `isolated_cpus`.

Configuration errors raise AnsibleFilterError, so the install stops before
the gNB config is rendered.
"""

from ansible.errors import AnsibleFilterError

MIN_PINNED_CPUS = 3
# Bounds a range typo such as `3-23000` before it allocates a huge list.
_MAX_CPU = 8191


def cpulist_expand(value, what="isolated_cpus"):
    """Parses a Linux CPU list into a sorted list of unique CPU numbers."""
    if isinstance(value, bool):
        raise AnsibleFilterError(f"{what}: expected a CPU list such as '3-23', got {value!r}")
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str) or not value.strip():
        raise AnsibleFilterError(f"{what}: expected a CPU list such as '3-23' or '28-33,84-89', got {value!r}")
    cpus = set()
    for part in value.replace(" ", "").split(","):
        lo, sep, hi = part.partition("-")
        try:
            first = int(lo)
            last = int(hi) if sep else first
        except ValueError:
            raise AnsibleFilterError(f"{what}: {part!r} in {value!r} is not a CPU number or range") from None
        if first < 0 or last < first or last > _MAX_CPU:
            raise AnsibleFilterError(f"{what}: {part!r} in {value!r} is not a valid CPU range")
        cpus.update(range(first, last + 1))
    return sorted(cpus)


def cpulist_compact(cpus):
    """Formats CPU numbers as a Linux CPU list, e.g. [5, 6, 7, 9] -> '5-7,9'."""
    cpus = sorted(set(int(c) for c in cpus))
    parts = []
    start = prev = None
    for c in cpus:
        if start is None:
            start = prev = c
        elif c == prev + 1:
            prev = c
        else:
            parts.append(f"{start}-{prev}" if prev > start else str(start))
            start = prev = c
    if start is not None:
        parts.append(f"{start}-{prev}" if prev > start else str(start))
    return ",".join(parts)


def parse_siblings(text):
    """Parses lines of `<cpu> <core_cpus_list>` into {cpu: {siblings}}.

    The siblings exclude the CPU itself. Blank or malformed lines are
    ignored, so a host without topology information yields an empty map.
    """
    siblings = {}
    for line in (text or "").splitlines():
        fields = line.split()
        if len(fields) != 2:
            continue
        try:
            cpu = int(fields[0])
            peers = cpulist_expand(fields[1], "core_cpus_list")
        except (ValueError, AnsibleFilterError):
            continue
        siblings[cpu] = set(peers) - {cpu}
    return siblings


def _override_cpu(value, key, isolated):
    cpus = cpulist_expand(value, f"cpu_pinning.{key}")
    outside = [c for c in cpus if c not in isolated]
    if outside:
        raise AnsibleFilterError(
            f"cpu_pinning.{key}: CPU {cpulist_compact(outside)} is not in isolated_cpus "
            f"({cpulist_compact(isolated)}); the gNB container is confined to isolated_cpus")
    return cpus


def ocudu_cpu_pinning(isolated_cpus, overrides=None, siblings=""):
    """Returns the pinning for the DPDK gNB.

    The result has `pinned` (bool), `cpuset` (the container cpuset, as a CPU
    list), and when pinned `timing_cpu` (int), `txrx_cpus` and
    `main_pool_cpus` (CPU lists). When not pinned, `reason` says why.
    """
    isolated = cpulist_expand(isolated_cpus)
    overrides = overrides or {}
    if not isinstance(overrides, dict):
        raise AnsibleFilterError(f"cpu_pinning: expected a mapping, got {overrides!r}")
    unknown = set(overrides) - {"ofh_timing_cpu", "ofh_txrx_cpu", "du_high_cpus"}
    if unknown:
        raise AnsibleFilterError(
            f"cpu_pinning: unknown key(s) {', '.join(sorted(unknown))}; "
            "expected ofh_timing_cpu, ofh_txrx_cpu, du_high_cpus")
    peers = parse_siblings(siblings) if isinstance(siblings, str) else dict(siblings or {})
    result = {"cpuset": cpulist_compact(isolated)}

    given = {k: _override_cpu(v, k, isolated) for k, v in overrides.items() if v not in (None, "")}
    if "ofh_timing_cpu" in given and len(given["ofh_timing_cpu"]) != 1:
        raise AnsibleFilterError("cpu_pinning.ofh_timing_cpu: the timing thread runs on exactly one CPU")
    roles = list(given.items())
    for i, (a, ca) in enumerate(roles):
        for b, cb in roles[i + 1:]:
            shared = set(ca) & set(cb)
            if shared:
                raise AnsibleFilterError(
                    f"cpu_pinning: {a} and {b} share CPU {cpulist_compact(shared)}; each role needs its own CPUs")

    if not given and len(isolated) < MIN_PINNED_CPUS:
        result.update(pinned=False, reason=(
            f"isolated_cpus has {len(isolated)} CPU(s); pinning needs at least {MIN_PINNED_CPUS} "
            "(OFH timing, OFH TX/RX, DU-high)"))
        return result

    free = [c for c in isolated if not any(c in cpus for cpus in given.values())]

    def take(avoid):
        for c in free:
            if c not in avoid:
                free.remove(c)
                return c
        if free:
            return free.pop(0)
        return None

    def siblings_of(cpus):
        out = set()
        for c in cpus:
            out |= peers.get(c, set())
        return out

    used = set(c for cpus in given.values() for c in cpus)
    timing = given.get("ofh_timing_cpu")
    if timing is None:
        c = take(siblings_of(used))
        timing = [c] if c is not None else None
    txrx = given.get("ofh_txrx_cpu")
    if txrx is None and timing is not None:
        c = take(siblings_of(timing) | siblings_of(used))
        txrx = [c] if c is not None else None
    pool = given.get("du_high_cpus")
    if pool is None and timing is not None and txrx is not None:
        quiet = siblings_of(timing) | siblings_of(txrx)
        pool = [c for c in free if c not in quiet] or list(free)

    missing = [name for name, cpus in (("ofh_timing_cpu", timing), ("ofh_txrx_cpu", txrx), ("du_high_cpus", pool)) if not cpus]
    if missing:
        raise AnsibleFilterError(
            f"isolated_cpus ({cpulist_compact(isolated)}) leaves no CPU for {', '.join(missing)} "
            "after the cpu_pinning overrides")

    result.update(
        pinned=True,
        timing_cpu=timing[0],
        txrx_cpus=cpulist_compact(txrx),
        main_pool_cpus=cpulist_compact(pool),
    )
    return result


class FilterModule(object):
    def filters(self):
        return {
            "ocudu_cpu_pinning": ocudu_cpu_pinning,
            "cpulist_expand": cpulist_expand,
            "cpulist_compact": cpulist_compact,
        }
