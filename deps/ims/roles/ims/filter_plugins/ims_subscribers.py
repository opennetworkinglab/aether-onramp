# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Turn the simapp configuration of the SD-Core into the subscriber ranges of
the ims chart (provisioning.subscribers).

simapp gives the keys of the subscribers as IMSI ranges (`subscribers`,
ueId-start..ueId-end) and their MSISDNs in the device groups, in either or
both of two forms:

- individual IMSIs and MSISDNs: two lists paired by position (`imsis`,
  `msisdns`);
- a range: `imsi-start`..`imsi-end`, with the MSISDNs from `msisdn-start`
  (to `msisdn-end`), one by one with the IMSIs.

The chart takes ranges in which IMSI and MSISDN both grow by one, so every
IMSI of a range of `subscribers` is paired with the MSISDN its device group
gives it, and consecutive pairs of one range are merged.

Only the device groups a network slice names (`network-slices[*]
.site-device-group`) are read: the core serves the IMSIs of no other group,
so those are left out, as is an IMSI that no such group holds. An IMSI of a
served device group without an MSISDN for it is an error: the IMS identifies a subscriber by its MSISDN as well
(the tel URI of its public user identity, TS 23.003 clause 13.4).
"""

from ansible.errors import AnsibleFilterError

# TS 23.003 clause 2.3: an IMSI has at most 15 digits.
_IMSI_MAX_DIGITS = 15
# An MSISDN is an E.164 number (TS 23.003 clause 3.3), of at most 15 digits
# (the canonical Tel URI of TS 23.003 clause 13.4).
_MSISDN_MAX_DIGITS = 15

_RANGE_KEYS = ("imsi-start", "imsi-end", "msisdn-start", "msisdn-end")


def _err(msg):
    raise AnsibleFilterError("simapp: %s" % msg)


def _digits(value, prefix, max_digits, path):
    text = str(value).strip()
    if text.startswith(prefix):
        text = text[len(prefix):]
    if not text.isdigit() or len(text) > max_digits:
        _err("%s: %r is not a number of at most %d digits" % (path, value, max_digits))
    return text


def _step(start, offset):
    """The number `offset` after `start`, keeping its leading zeros, as the
    chart steps an MSISDN."""
    return str(int(start) + offset).zfill(len(start))


class _DeviceGroups(object):
    """The MSISDN every device group gives an IMSI."""

    def __init__(self, groups, served):
        self.listed = {}  # IMSI -> [(MSISDN or None, group)]
        self.ranges = []  # (first IMSI, last IMSI, MSISDN of the first, group)
        for group in groups or []:
            name = str(group.get("name", ""))
            if name in served:
                self._lists(group, name)
                self._range(group, name)

    def _lists(self, group, name):
        path = "device-groups.%s" % name
        msisdns = group.get("msisdns") or []
        for j, imsi in enumerate(group.get("imsis") or []):
            imsi = _digits(imsi, "imsi-", _IMSI_MAX_DIGITS, "%s.imsis[%d]" % (path, j))
            msisdn = None
            if j < len(msisdns):
                msisdn = _digits(msisdns[j], "msisdn-", _MSISDN_MAX_DIGITS, "%s.msisdns[%d]" % (path, j))
            self.listed.setdefault(imsi, []).append((msisdn, name))

    def _range(self, group, name):
        path = "device-groups.%s" % name
        given = [k for k in _RANGE_KEYS if group.get(k) not in (None, "")]
        if not given:
            return
        if "imsi-start" not in given or "imsi-end" not in given:
            _err("%s: sets %s, but a range of IMSIs needs both imsi-start and imsi-end" % (path, ", ".join(given)))
        first = _digits(group["imsi-start"], "imsi-", _IMSI_MAX_DIGITS, path + ".imsi-start")
        last = _digits(group["imsi-end"], "imsi-", _IMSI_MAX_DIGITS, path + ".imsi-end")
        if len(first) != len(last) or int(last) < int(first):
            _err("%s: %s-%s is not a range of IMSIs" % (path, first, last))
        msisdn = None
        if "msisdn-start" in given:
            msisdn = _digits(group["msisdn-start"], "msisdn-", _MSISDN_MAX_DIGITS, path + ".msisdn-start")
            final = _step(msisdn, int(last) - int(first))
            if len(final) > _MSISDN_MAX_DIGITS:
                _err("%s: the MSISDNs from %s for %d IMSIs exceed %d digits"
                     % (path, msisdn, int(last) - int(first) + 1, _MSISDN_MAX_DIGITS))
            if "msisdn-end" in given:
                end = _digits(group["msisdn-end"], "msisdn-", _MSISDN_MAX_DIGITS, path + ".msisdn-end")
                if int(end) != int(final):
                    _err("%s: msisdn-start..msisdn-end (%s-%s) does not hold one MSISDN for every IMSI of %s-%s"
                         % (path, msisdn, end, first, last))
        elif "msisdn-end" in given:
            _err("%s: msisdn-end without msisdn-start" % path)
        self.ranges.append((first, last, msisdn, name))

    def msisdn(self, imsi):
        """(MSISDN, group) of an IMSI, (None, group) when its group gives it
        none, or None when no device group holds it."""
        found = list(self.listed.get(imsi, []))
        n = int(imsi)
        for first, last, msisdn, name in self.ranges:
            if len(first) == len(imsi) and int(first) <= n <= int(last):
                found.append((_step(msisdn, n - int(first)) if msisdn else None, name))
        if not found:
            return None
        values = sorted({m for m, _ in found if m is not None})
        if len(values) > 1:
            _err("IMSI %s has different MSISDNs in device groups %s"
                 % (imsi, ", ".join(sorted({g for _, g in found}))))
        if not values:
            return None, found[0][1]
        return values[0], next(g for m, g in found if m == values[0])


def simapp_ims_subscribers(simapp):
    """Return the ranges of provisioning.subscribers of the ims chart for the
    `configuration` of simapp.yaml."""
    if not isinstance(simapp, dict):
        _err("the configuration of simapp.yaml is not a mapping")
    served = {str(name) for sl in simapp.get("network-slices") or []
              for name in sl.get("site-device-group") or []}
    groups = _DeviceGroups(simapp.get("device-groups"), served)
    ranges = []
    for i, sub in enumerate(simapp.get("subscribers") or []):
        path = "subscribers[%d]" % i
        start = _digits(sub.get("ueId-start", ""), "imsi-", _IMSI_MAX_DIGITS, path + ".ueId-start")
        end = _digits(sub.get("ueId-end", ""), "imsi-", _IMSI_MAX_DIGITS, path + ".ueId-end")
        if len(start) != len(end) or int(end) < int(start):
            _err("%s: %s-%s is not a range of IMSIs" % (path, start, end))
        try:
            sqn = int(str(sub.get("sequenceNumber", "0")), 16)
        except ValueError:
            _err("%s.sequenceNumber: %r is not hexadecimal" % (path, sub.get("sequenceNumber")))
        common = {"key": str(sub.get("key", "")), "opc": str(sub.get("opc", "")), "sqn": sqn}

        current = None
        for n in range(int(start), int(end) + 1):
            imsi = "%0*d" % (len(start), n)
            found = groups.msisdn(imsi)
            if found is None:
                current = None
                continue
            msisdn, group = found
            if msisdn is None:
                _err("IMSI %s of device group %s has no MSISDN (msisdns has fewer entries than imsis, "
                     "or the group has imsi-start without msisdn-start)" % (imsi, group))
            if (current is not None
                    and int(current["imsiEnd"]) + 1 == n
                    and _step(current["msisdnStart"], n - int(current["imsiStart"])) == msisdn):
                current["imsiEnd"] = imsi
                continue
            current = dict(common, imsiStart=imsi, imsiEnd=imsi, msisdnStart=msisdn)
            ranges.append(current)

    if not ranges:
        _err("no IMSI of subscribers is in a device group of a network slice (site-device-group), "
             "so there is no subscriber to provision")
    return ranges


class FilterModule(object):
    def filters(self):
        return {"simapp_ims_subscribers": simapp_ims_subscribers}
