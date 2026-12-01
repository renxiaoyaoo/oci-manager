# Operator tools

One-off operational scripts used to run the fleet behind OCI Manager
(account discovery, launches, IPv6 setup, audits). They are not part of
the web app. Each script reads OCI profiles from the managed config
(`/oci/config` inside the app container, `runtime/oci/config` on the Pi).

Run one inside the app container (has the OCI SDK and the profiles):

```sh
cp tools/<script>.py ~/apps/tools/oci-manager/data/
docker exec oci-manager python3 /data/<script>.py [profile]
rm ~/apps/tools/oci-manager/data/<script>.py
```

| Script | Purpose |
| --- | --- |
| `discover.py` | Per-account discovery: ADs, VCN, subnet, A1/E2 image OCIDs |
| `imgcheck.py` | Check Ubuntu image availability per region/shape |
| `limits.py` | Service limits (A1/Micro quotas) per account |
| `amd_discover.py` | Frankfurt AMD launch recon (ADs, images) |
| `amd_launch2.py` | Singapore AMD launch retry loop (paused; supersedes amd_launch.py) |
| `fra_retry.py` | Frankfurt AMD launch attempts across ADs |
| `ipv6_setup.py` | Enable IPv6 on a VCN: prefix, subnet CIDR, route |
| `ipv6_assign.py` | Assign an IPv6 address to an instance VNIC |
| `ipv6_enable.py` | Security-list IPv6 rules incl. the egress ::/0 fix |
| `fix_egress6.py` | Add the missing IPv6 egress rule (fra-1 incident) |
| `rename_inst.py` | Rename an instance display name via API |
| `audit.py` | Account audit round 1: IAM, network, compute, buckets vs factory state |
| `audit4.py` | Account audit round 2: other services + last-month cost (audit2/3 were broken iterations) |
| `ssh_keys.txt` | Fleet SSH public key set injected into new instances |
