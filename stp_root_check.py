#!/usr/bin/env python3
"""Check that every VLAN's spanning-tree root is the switch you designed.

Feed it `show spanning-tree root` captures from your switches and the MAC
address (base MAC / bridge ID) of the intended root. It reports VLANs whose
root is somewhere else, VLANs where switches disagree about the root, and
VLANs whose root won with the default priority, which means nobody set it.

    python stp_root_check.py captures/*.txt --expect aabb.cc00.0100
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

ROW = re.compile(
    r"^VLAN0*(?P<vlan>\d+)[ \t]+(?P<priority>\d+)[ \t]+(?P<mac>[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4})"
    r"[ \t]+(?P<cost>\d+)[ \t]+\d+[ \t]+\d+[ \t]+\d+[ \t]*(?P<port>\S*)",
    re.MULTILINE,
)
DEFAULT_PRIORITY = 32768


@dataclass(frozen=True)
class RootEntry:
    switch: str
    vlan: int
    priority: int
    mac: str
    cost: int
    root_port: str


def parse(text: str, switch: str = "") -> list[RootEntry]:
    return [
        RootEntry(switch, int(m["vlan"]), int(m["priority"]), m["mac"].lower(), int(m["cost"]), m["port"])
        for m in ROW.finditer(text)
    ]


def normalize_mac(mac: str) -> str:
    digits = re.sub(r"[^0-9a-fA-F]", "", mac).lower()
    if len(digits) != 12:
        raise ValueError(f"not a MAC address: {mac}")
    return f"{digits[0:4]}.{digits[4:8]}.{digits[8:12]}"


def check(entries: list[RootEntry], expected_mac: str | None) -> list[str]:
    findings = []
    by_vlan: dict[int, list[RootEntry]] = defaultdict(list)
    for e in entries:
        by_vlan[e.vlan].append(e)

    for vlan in sorted(by_vlan):
        rows = by_vlan[vlan]
        roots = {(r.priority, r.mac) for r in rows}
        if len(roots) > 1:
            seen = ", ".join(f"{r.switch}: {r.mac}/{r.priority}" for r in rows)
            findings.append(f"VLAN {vlan}: switches disagree about the root ({seen}); look for a "
                            "pruned trunk, a filtered BPDU or a partitioned VLAN")
            continue
        priority, mac = next(iter(roots))
        if priority - vlan == DEFAULT_PRIORITY:
            findings.append(f"VLAN {vlan}: root {mac} won with default priority {priority}; "
                            "set a root priority on purpose")
        if expected_mac and mac != expected_mac:
            findings.append(f"VLAN {vlan}: root is {mac}, expected {expected_mac}")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify spanning-tree root placement")
    parser.add_argument("files", nargs="+", help="`show spanning-tree root` captures, one per switch")
    parser.add_argument("--expect", help="MAC address of the intended root bridge")
    args = parser.parse_args(argv)

    expected = normalize_mac(args.expect) if args.expect else None
    entries: list[RootEntry] = []
    for path in args.files:
        entries.extend(parse(Path(path).read_text(encoding="utf-8", errors="replace"), Path(path).stem))
    if not entries:
        print("No spanning-tree root rows found. Capture `show spanning-tree root`.", file=sys.stderr)
        return 1

    findings = check(entries, expected)
    vlans = len({e.vlan for e in entries})
    if not findings:
        print(f"OK: {vlans} VLANs checked across {len(args.files)} switch(es).")
        return 0
    for line in findings:
        print(line)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
