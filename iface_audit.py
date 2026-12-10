#!/usr/bin/env python3
"""Audit Cisco IOS `show interfaces` output for the problems that cause
slow or flaky links: CRC and input errors, half duplex, late collisions,
output drops, resets and err-disabled ports.

Save `show interfaces` from each switch to a text file, then:

    python iface_audit.py captures/*.txt
    python iface_audit.py captures/*.txt --format csv > findings.csv

Read-only: it never connects to a device.
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HEADER = re.compile(
    r"^(?P<name>\S+) is (?P<status>up|down|administratively down), "
    r"line protocol is (?P<protocol>\S+)(?: \((?P<reason>[^)]+)\))?",
    re.MULTILINE,
)
PATTERNS = {
    "description": re.compile(r"^\s+Description: (.*)$", re.MULTILINE),
    "duplex": re.compile(r"^\s+(Full|Half|Auto)-duplex", re.MULTILINE | re.IGNORECASE),
    "input_errors": re.compile(r"(\d+) input errors, (\d+) CRC"),
    "output": re.compile(r"(\d+) output errors, (?:(\d+) collisions, )?(\d+) interface resets"),
    "late_collisions": re.compile(r"(\d+) late collision"),
    "output_drops": re.compile(r"Total output drops: (\d+)"),
}


@dataclass
class Interface:
    device: str
    name: str
    status: str
    protocol: str
    reason: str = ""
    description: str = ""
    duplex: str = ""
    input_errors: int = 0
    crc: int = 0
    output_errors: int = 0
    collisions: int = 0
    resets: int = 0
    late_collisions: int = 0
    output_drops: int = 0
    findings: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Thresholds:
    input_errors: int = 0
    crc: int = 0
    output_drops: int = 1000
    resets: int = 5


def parse(text: str, device: str = "") -> list[Interface]:
    headers = list(HEADER.finditer(text))
    interfaces = []
    for i, match in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        block = text[match.start():end]
        iface = Interface(
            device=device,
            name=match["name"],
            status=match["status"],
            protocol=match["protocol"],
            reason=match["reason"] or "",
        )
        if m := PATTERNS["description"].search(block):
            iface.description = m.group(1).strip()
        if m := PATTERNS["duplex"].search(block):
            iface.duplex = m.group(1).lower()
        if m := PATTERNS["input_errors"].search(block):
            iface.input_errors, iface.crc = int(m.group(1)), int(m.group(2))
        if m := PATTERNS["output"].search(block):
            iface.output_errors = int(m.group(1))
            iface.collisions = int(m.group(2) or 0)
            iface.resets = int(m.group(3))
        if m := PATTERNS["late_collisions"].search(block):
            iface.late_collisions = int(m.group(1))
        if m := PATTERNS["output_drops"].search(block):
            iface.output_drops = int(m.group(1))
        interfaces.append(iface)
    return interfaces


def audit(iface: Interface, limits: Thresholds) -> Interface:
    f = iface.findings
    if "err-disabled" in iface.reason:
        f.append(("high", "port is err-disabled; check the log for the cause before re-enabling"))
    if iface.status != "up":
        return iface
    if iface.duplex == "half":
        f.append(("high", "half duplex on an up port; check for a duplex mismatch or a hub"))
    if iface.late_collisions > 0:
        f.append(("high", f"{iface.late_collisions} late collisions: classic duplex mismatch symptom"))
    if iface.crc > limits.crc:
        f.append(("medium", f"{iface.crc} CRC errors: check cable, patch panel, SFP or optics"))
    if iface.input_errors > limits.input_errors and iface.input_errors != iface.crc:
        f.append(("medium", f"{iface.input_errors} input errors"))
    if iface.output_drops > limits.output_drops:
        f.append(("low", f"{iface.output_drops} output drops: congestion or a speed step-down"))
    if iface.resets > limits.resets:
        f.append(("low", f"{iface.resets} interface resets: flapping link or keepalive issues"))
    return iface


def render_table(rows: list[Interface]) -> str:
    lines = ["| Device | Interface | Description | Severity | Finding |", "|---|---|---|---|---|"]
    for r in rows:
        for severity, text in r.findings:
            lines.append(f"| {r.device} | {r.name} | {r.description} | {severity} | {text} |")
    return "\n".join(lines) + "\n"


def render_csv(rows: list[Interface]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["device", "interface", "description", "severity", "finding"])
    for r in rows:
        for severity, text in r.findings:
            writer.writerow([r.device, r.name, r.description, severity, text])
    return buf.getvalue()


SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit `show interfaces` captures")
    parser.add_argument("files", nargs="+", help="text files with `show interfaces` output")
    parser.add_argument("--format", choices=["markdown", "csv"], default="markdown")
    parser.add_argument("--max-output-drops", type=int, default=1000)
    args = parser.parse_args(argv)

    limits = Thresholds(output_drops=args.max_output_drops)
    flagged = []
    for path in args.files:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        for iface in parse(text, device=Path(path).stem):
            if audit(iface, limits).findings:
                flagged.append(iface)

    flagged.sort(key=lambda i: min(SEVERITY_ORDER[s] for s, _ in i.findings))
    if not flagged:
        print("No findings.")
        return 0
    sys.stdout.write(render_csv(flagged) if args.format == "csv" else render_table(flagged))
    return 2 if any(s == "high" for i in flagged for s, _ in i.findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
