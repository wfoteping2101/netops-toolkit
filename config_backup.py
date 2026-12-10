#!/usr/bin/env python3
"""Back up running configs over SSH and show what changed since last time.

Reads an inventory CSV (hostname,host,device_type), logs in with Netmiko,
saves each running config with a timestamp, and writes a unified diff
against the previous backup. Lines that change on every run (timestamps,
byte counts, NTP drift) are stripped so the diff shows real changes only.

    export NETOPS_USER=netadmin          # password is prompted, never stored
    python config_backup.py inventory.csv --out backups
    python config_backup.py inventory.csv --dry-run

Read-only on the devices: the only command sent is `show running-config`.
Requires `pip install netmiko` for real runs; --dry-run needs nothing.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import getpass
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

VOLATILE = [
    re.compile(r"^Building configuration"),
    re.compile(r"^Current configuration\s*:"),
    re.compile(r"^! Last configuration change at"),
    re.compile(r"^! NVRAM config last updated at"),
    re.compile(r"^! No configuration change since last restart"),
    re.compile(r"^ntp clock-period"),
]


def normalize(config: str) -> str:
    """Drop volatile lines and trailing whitespace so diffs only show real changes."""
    kept = [line.rstrip() for line in config.splitlines()
            if not any(p.match(line.strip()) for p in VOLATILE)]
    while kept and not kept[0]:
        kept.pop(0)
    return "\n".join(kept).strip() + "\n"


def diff(old: str, new: str, name: str) -> str:
    return "".join(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile=f"{name}/previous", tofile=f"{name}/current",
    ))


def read_inventory(path: str) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("hostname") and not r["hostname"].startswith("#")]
    for r in rows:
        r.setdefault("device_type", "cisco_ios")
        if not r.get("device_type"):
            r["device_type"] = "cisco_ios"
    return rows


def save(out_dir: Path, hostname: str, config: str, stamp: str) -> tuple[Path, str]:
    """Write the new backup and return (path, diff against the previous latest)."""
    device_dir = out_dir / hostname
    device_dir.mkdir(parents=True, exist_ok=True)
    latest = device_dir / "latest.cfg"
    previous = latest.read_text(encoding="utf-8") if latest.exists() else ""
    snapshot = device_dir / f"{stamp}.cfg"
    snapshot.write_text(config, encoding="utf-8")
    latest.write_text(config, encoding="utf-8")
    change = diff(previous, config, hostname) if previous else ""
    if change:
        (device_dir / f"{stamp}.diff").write_text(change, encoding="utf-8")
    return snapshot, change


def fetch(device: dict[str, str], username: str, password: str) -> str:
    from netmiko import ConnectHandler  # imported here so --dry-run and tests need no netmiko

    params = {
        "device_type": device["device_type"],
        "host": device["host"],
        "username": username,
        "password": password,
        "fast_cli": False,
    }
    with ConnectHandler(**params) as conn:
        return conn.send_command("show running-config", read_timeout=120)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SSH config backup with diff")
    parser.add_argument("inventory", help="CSV with hostname,host,device_type")
    parser.add_argument("--out", default="backups", help="output folder (default: backups)")
    parser.add_argument("--dry-run", action="store_true", help="list what would run, connect to nothing")
    args = parser.parse_args(argv)

    devices = read_inventory(args.inventory)
    if args.dry_run:
        for d in devices:
            print(f"would back up {d['hostname']} ({d['host']}, {d['device_type']})")
        return 0

    username = os.environ.get("NETOPS_USER") or input("Username: ")
    password = os.environ.get("NETOPS_PASS") or getpass.getpass("Password: ")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out)

    failures = 0
    for d in devices:
        try:
            config = normalize(fetch(d, username, password))
        except Exception as exc:  # one bad device must not stop the run
            failures += 1
            print(f"FAIL  {d['hostname']}: {exc.__class__.__name__}: {exc}", file=sys.stderr)
            continue
        _, change = save(out_dir, d["hostname"], config, stamp)
        changed = sum(1 for line in change.splitlines()
                      if line[:1] in "+-" and not line.startswith(("+++", "---")))
        print(f"OK    {d['hostname']}: {'no changes' if not change else f'{changed} changed lines'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
