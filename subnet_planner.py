#!/usr/bin/env python3
"""Plan VLAN subnets for a site from a short JSON description.

Give it a supernet and the VLANs you need with their host counts. It sizes
each subnet with room for growth and reserved addresses, allocates the
largest first so nothing fragments, and prints a plan with gateway and DHCP
range for every VLAN.

    python subnet_planner.py examples/site.json
    python subnet_planner.py examples/site.json --format csv > plan.csv
"""
from __future__ import annotations

import argparse
import csv
import io
import ipaddress
import json
import math
import sys
from dataclasses import dataclass


@dataclass
class VlanRequest:
    vlan_id: int
    name: str
    hosts: int


@dataclass
class PlannedVlan:
    vlan_id: int
    name: str
    hosts: int
    network: ipaddress.IPv4Network
    gateway: ipaddress.IPv4Address
    dhcp_start: ipaddress.IPv4Address
    dhcp_end: ipaddress.IPv4Address

    @property
    def usable(self) -> int:
        return self.network.num_addresses - 2


class PlanError(ValueError):
    """Raised when the requested VLANs cannot fit in the supernet."""


def prefix_for(hosts: int, growth: float, reserved: int) -> int:
    """Smallest prefix length that fits hosts plus growth, reserved addresses,
    network and broadcast."""
    if hosts < 1:
        raise PlanError("each VLAN needs at least one host")
    needed = math.ceil(hosts * (1 + growth)) + reserved + 2
    bits = max(2, math.ceil(math.log2(needed)))
    return 32 - bits


def plan(supernet: str, vlans: list[VlanRequest], growth: float = 0.25,
         reserved: int = 10) -> list[PlannedVlan]:
    net = ipaddress.ip_network(supernet, strict=True)
    if net.version != 4:
        raise PlanError("only IPv4 supernets are supported")

    ids = [v.vlan_id for v in vlans]
    if len(ids) != len(set(ids)):
        raise PlanError("duplicate VLAN IDs in the request")
    for v in vlans:
        if not 1 <= v.vlan_id <= 4094:
            raise PlanError(f"VLAN {v.vlan_id} is outside 1-4094")

    sized = sorted(
        ((prefix_for(v.hosts, growth, reserved), v) for v in vlans),
        key=lambda item: (item[0], item[1].vlan_id),
    )

    taken: list[ipaddress.IPv4Network] = []
    result: list[PlannedVlan] = []
    for prefix, req in sized:
        if prefix < net.prefixlen:
            raise PlanError(f"VLAN {req.vlan_id} ({req.hosts} hosts) is larger than {net}")
        chosen = None
        for candidate in net.subnets(new_prefix=prefix):
            if not any(candidate.overlaps(t) for t in taken):
                chosen = candidate
                break
        if chosen is None:
            raise PlanError(f"no room left in {net} for VLAN {req.vlan_id} (/{prefix})")
        taken.append(chosen)
        hosts = list(chosen.hosts())
        gateway = hosts[0]
        start_index = min(reserved, len(hosts) - 1)
        result.append(PlannedVlan(
            vlan_id=req.vlan_id,
            name=req.name,
            hosts=req.hosts,
            network=chosen,
            gateway=gateway,
            dhcp_start=hosts[start_index],
            dhcp_end=hosts[-1],
        ))
    return sorted(result, key=lambda p: p.vlan_id)


def load_request(path: str) -> tuple[str, list[VlanRequest], float, int, str]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    vlans = [VlanRequest(int(v["id"]), str(v["name"]), int(v["hosts"])) for v in data["vlans"]]
    return (data["supernet"], vlans, float(data.get("growth", 0.25)),
            int(data.get("reserved", 10)), str(data.get("site", "")))


def render_markdown(site: str, rows: list[PlannedVlan]) -> str:
    out = []
    if site:
        out.append(f"## {site} VLAN plan\n")
    out.append("| VLAN | Name | Hosts | Subnet | Mask | Gateway | DHCP range | Usable |")
    out.append("|---|---|---|---|---|---|---|---|")
    for r in rows:
        out.append(
            f"| {r.vlan_id} | {r.name} | {r.hosts} | {r.network} | {r.network.netmask} | "
            f"{r.gateway} | {r.dhcp_start} - {r.dhcp_end} | {r.usable} |"
        )
    return "\n".join(out) + "\n"


def render_csv(rows: list[PlannedVlan]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["vlan", "name", "hosts", "subnet", "mask", "gateway", "dhcp_start", "dhcp_end", "usable"])
    for r in rows:
        writer.writerow([r.vlan_id, r.name, r.hosts, str(r.network), str(r.network.netmask),
                         str(r.gateway), str(r.dhcp_start), str(r.dhcp_end), r.usable])
    return buf.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("request", help="JSON file describing the site")
    parser.add_argument("--format", choices=["markdown", "csv"], default="markdown")
    args = parser.parse_args(argv)

    supernet, vlans, growth, reserved, site = load_request(args.request)
    try:
        rows = plan(supernet, vlans, growth, reserved)
    except PlanError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(render_csv(rows) if args.format == "csv" else render_markdown(site, rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
