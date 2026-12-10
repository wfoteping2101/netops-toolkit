import ipaddress
import json
from pathlib import Path

import pytest

import config_backup
import iface_audit
import stp_root_check
import subnet_planner

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


# ---------------- subnet_planner ----------------

def test_prefix_sizing_includes_growth_and_reserved():
    # 300 hosts * 1.25 = 375, + 10 reserved + 2 = 387 -> /23 (510 usable)
    assert subnet_planner.prefix_for(300, 0.25, 10) == 23
    # 20 hosts * 1.25 = 25, + 12 = 37 -> /26
    assert subnet_planner.prefix_for(20, 0.25, 10) == 26


def test_plan_fits_without_overlap_and_inside_supernet():
    supernet, vlans, growth, reserved, _ = subnet_planner.load_request(EXAMPLES / "site.json")
    rows = subnet_planner.plan(supernet, vlans, growth, reserved)
    nets = [r.network for r in rows]
    parent = ipaddress.ip_network(supernet)
    assert all(n.subnet_of(parent) for n in nets)
    for i, a in enumerate(nets):
        for b in nets[i + 1:]:
            assert not a.overlaps(b)
    staff = next(r for r in rows if r.vlan_id == 10)
    assert staff.network.prefixlen == 23
    assert staff.gateway == staff.network.network_address + 1
    assert staff.dhcp_start == staff.network.network_address + 11


def test_plan_raises_when_full():
    vlans = [subnet_planner.VlanRequest(10, "A", 200), subnet_planner.VlanRequest(20, "B", 200)]
    with pytest.raises(subnet_planner.PlanError):
        subnet_planner.plan("10.0.0.0/24", vlans)


def test_duplicate_vlan_rejected():
    vlans = [subnet_planner.VlanRequest(10, "A", 5), subnet_planner.VlanRequest(10, "B", 5)]
    with pytest.raises(subnet_planner.PlanError):
        subnet_planner.plan("10.0.0.0/24", vlans)


def test_csv_output_has_header_and_rows(tmp_path):
    rows = subnet_planner.plan("10.0.0.0/24", [subnet_planner.VlanRequest(10, "A", 20)])
    text = subnet_planner.render_csv(rows)
    assert text.splitlines()[0].startswith("vlan,name,hosts,subnet")
    assert "10.0.0.0/26" in text


# ---------------- iface_audit ----------------

def audited():
    text = (EXAMPLES / "captures" / "SITE01-ASW1.txt").read_text()
    return {i.name: iface_audit.audit(i, iface_audit.Thresholds()) for i in iface_audit.parse(text, "ASW1")}


def test_parses_every_interface():
    assert set(audited()) == {"GigabitEthernet1/0/1", "GigabitEthernet1/0/2",
                              "GigabitEthernet1/0/3", "GigabitEthernet1/1/1"}


def test_half_duplex_and_late_collisions_flagged_high():
    findings = audited()["GigabitEthernet1/0/1"].findings
    highs = [t for s, t in findings if s == "high"]
    assert any("half duplex" in t for t in highs)
    assert any("late collisions" in t for t in highs)
    assert any("35 CRC" in t for s, t in findings)


def test_clean_port_has_no_findings():
    assert audited()["GigabitEthernet1/0/2"].findings == []


def test_err_disabled_flagged():
    findings = audited()["GigabitEthernet1/0/3"].findings
    assert findings and findings[0][0] == "high" and "err-disabled" in findings[0][1]


def test_uplink_crc_and_drops():
    iface = audited()["GigabitEthernet1/1/1"]
    assert iface.crc == 2210 and iface.output_drops == 48211
    texts = " ".join(t for _, t in iface.findings)
    assert "CRC" in texts and "output drops" in texts


# ---------------- stp_root_check ----------------

def stp_entries():
    entries = []
    for name in ("SITE01-ASW1-stp.txt", "SITE01-CSW1-stp.txt"):
        entries += stp_root_check.parse((EXAMPLES / "captures" / name).read_text(), name)
    return entries


def test_stp_parse():
    entries = stp_entries()
    assert len(entries) == 6
    first = entries[0]
    assert (first.vlan, first.priority, first.mac, first.root_port) == (10, 4106, "aabb.cc00.0100", "Gi1/1/1")


def test_stp_disagreement_detected():
    findings = stp_root_check.check(stp_entries(), "aabb.cc00.0100")
    assert len(findings) == 1 and findings[0].startswith("VLAN 30") and "disagree" in findings[0]


def test_stp_default_priority_and_wrong_root():
    entries = [e for e in stp_entries() if e.switch.startswith("SITE01-ASW1")]
    findings = stp_root_check.check(entries, "aabb.cc00.0100")
    assert any("default priority" in f for f in findings)
    assert any("expected aabb.cc00.0100" in f for f in findings)


def test_normalize_mac_formats():
    assert stp_root_check.normalize_mac("AA:BB:CC:00:01:00") == "aabb.cc00.0100"
    with pytest.raises(ValueError):
        stp_root_check.normalize_mac("not-a-mac")


# ---------------- config_backup ----------------

RAW = """Building configuration...

Current configuration : 1234 bytes
!
! Last configuration change at 10:01:02 UTC Mon Dec 7 2026 by netadmin
!
version 17.9
hostname SITE01-ASW1
ntp clock-period 36028797018963968
!
end
"""


def test_normalize_strips_volatile_lines():
    out = config_backup.normalize(RAW)
    assert "Building configuration" not in out
    assert "Current configuration" not in out
    assert "Last configuration change" not in out
    assert "ntp clock-period" not in out
    assert "hostname SITE01-ASW1" in out


def test_save_writes_diff_only_on_change(tmp_path):
    first = config_backup.normalize(RAW)
    _, change = config_backup.save(tmp_path, "ASW1", first, "20261210T000000Z")
    assert change == ""
    second = first.replace("hostname SITE01-ASW1", "hostname SITE01-ASW1\nlogging host 10.40.3.250")
    _, change = config_backup.save(tmp_path, "ASW1", second, "20261211T000000Z")
    assert "+logging host 10.40.3.250" in change
    assert (tmp_path / "ASW1" / "20261211T000000Z.diff").exists()
    assert (tmp_path / "ASW1" / "latest.cfg").read_text() == second


def test_inventory_and_dry_run(capsys):
    rows = config_backup.read_inventory(EXAMPLES / "inventory.csv")
    assert [r["hostname"] for r in rows] == ["SITE01-CSW1", "SITE01-ASW1", "SITE01-ASW2"]
    assert config_backup.main([str(EXAMPLES / "inventory.csv"), "--dry-run"]) == 0
    assert "would back up SITE01-CSW1" in capsys.readouterr().out
