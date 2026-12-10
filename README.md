# netops-toolkit

Small Python tools for network operations. Each one does one job, reads plain text or CSV, and runs on the Python that ships with most admin laptops. Three of the four never touch a device: you paste `show` output into a file and they read it. The fourth logs in read-only.

| Tool | Question it answers |
|---|---|
| [`subnet_planner.py`](subnet_planner.py) | How do I carve this site's address block into VLANs with room to grow? |
| [`iface_audit.py`](iface_audit.py) | Which ports have CRC errors, half duplex, late collisions, drops or err-disabled status? |
| [`stp_root_check.py`](stp_root_check.py) | Is the spanning-tree root for every VLAN the switch I designed, and do all switches agree? |
| [`config_backup.py`](config_backup.py) | What changed in each running config since the last backup? |

## Install

```
git clone https://github.com/wfoteping2101/netops-toolkit
cd netops-toolkit
python -m pip install -r requirements-dev.txt   # pytest, for the tests
python -m pip install -r requirements.txt       # netmiko, only for config_backup.py
```

Python 3.9 or newer.

## subnet_planner.py

Describe the site in JSON ([example](examples/site.json)): a supernet, a growth factor, how many addresses to reserve at the start of each subnet for gateways and static devices, and the VLANs with their host counts.

```
python subnet_planner.py examples/site.json
```

| VLAN | Name | Hosts | Subnet | Mask | Gateway | DHCP range | Usable |
|---|---|---|---|---|---|---|---|
| 10 | STAFF | 300 | 10.40.0.0/23 | 255.255.254.0 | 10.40.0.1 | 10.40.0.11 - 10.40.1.254 | 510 |
| 20 | VOICE | 80 | 10.40.2.0/25 | 255.255.255.128 | 10.40.2.1 | 10.40.2.11 - 10.40.2.126 | 126 |
| 30 | GUEST | 60 | 10.40.2.128/25 | 255.255.255.128 | 10.40.2.129 | 10.40.2.139 - 10.40.2.254 | 126 |
| 40 | CAMERAS | 40 | 10.40.3.0/26 | 255.255.255.192 | 10.40.3.1 | 10.40.3.11 - 10.40.3.62 | 62 |
| 60 | PRINTERS | 20 | 10.40.3.64/26 | 255.255.255.192 | 10.40.3.65 | 10.40.3.75 - 10.40.3.126 | 62 |
| 99 | MGMT | 30 | 10.40.3.128/26 | 255.255.255.192 | 10.40.3.129 | 10.40.3.139 - 10.40.3.190 | 62 |

Largest subnets are placed first, on their natural boundaries, so the block does not fragment. If the VLANs do not fit, it says which one ran out of room. `--format csv` gives a file you can import into an IPAM or a spreadsheet.

## iface_audit.py

Capture `show interfaces` from each switch into a text file named after the switch, then:

```
python iface_audit.py examples/captures/SITE01-ASW1.txt
```

| Device | Interface | Description | Severity | Finding |
|---|---|---|---|---|
| SITE01-ASW1 | GigabitEthernet1/0/1 | RECEPTION-PC | high | half duplex on an up port; check for a duplex mismatch or a hub |
| SITE01-ASW1 | GigabitEthernet1/0/1 | RECEPTION-PC | high | 4 late collisions: classic duplex mismatch symptom |
| SITE01-ASW1 | GigabitEthernet1/0/3 | CONF-ROOM | high | port is err-disabled; check the log for the cause before re-enabling |
| SITE01-ASW1 | GigabitEthernet1/1/1 | UPLINK-TO-CSW1 | medium | 2210 CRC errors: check cable, patch panel, SFP or optics |
| SITE01-ASW1 | GigabitEthernet1/1/1 | UPLINK-TO-CSW1 | low | 48211 output drops: congestion or a speed step-down |

Exit code 2 when there is a high-severity finding, so it can gate a scheduled check. Counters are cumulative since the last `clear counters`; clear them, wait a day, capture again for a clean picture.

## stp_root_check.py

Capture `show spanning-tree root` from each switch, then give the MAC of the switch that should be root:

```
python stp_root_check.py examples/captures/*-stp.txt --expect aa:bb:cc:00:01:00
```

```
VLAN 30: switches disagree about the root (SITE01-ASW1-stp: aabb.cc00.0300/32798, SITE01-CSW1-stp: aabb.cc00.0100/4126); look for a pruned trunk, a filtered BPDU or a partitioned VLAN
```

It also flags any VLAN whose root won with the default priority (32768 + VLAN), which means nobody chose the root.

## config_backup.py

```
export NETOPS_USER=netadmin
python config_backup.py examples/inventory.csv --dry-run
python config_backup.py examples/inventory.csv --out backups
```

- Sends one command per device: `show running-config`. Nothing is changed.
- Prompts for the password; it is never written to disk. Use a read-only account.
- Writes `backups/<hostname>/<timestamp>.cfg`, updates `latest.cfg`, and writes a `.diff` when something changed.
- Strips lines that change on every run (build banner, byte count, last-change timestamps, NTP clock period), so the diff shows real changes.
- One unreachable device does not stop the run; failures are listed and the exit code is 1.

Keep `backups/` out of public repositories. Running configs hold password hashes and keys.

## Tests

```
python -m pytest
```

## License

MIT
