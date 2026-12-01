import oci, sys, json
profile = sys.argv[1]
cfg = oci.config.from_file("/oci/config", profile); ten = cfg["tenancy"]
out = {"profile": profile, "region": cfg.get("region")}
def safe(fn, default=None):
    try: return fn()
    except Exception as e: return f"<{type(e).__name__}: {str(e)[:90]}>"
ident = oci.identity.IdentityClient(cfg)
out["regions_subscribed"] = safe(lambda: [r.region_name for r in ident.list_region_subscriptions(ten).data])
out["compartments"] = safe(lambda: [c.name for c in ident.list_compartments(ten, compartment_id_in_subtree=True).data if c.lifecycle_state=="ACTIVE"])
users = safe(lambda: ident.list_users(ten).data, [])
if isinstance(users, list):
    out["users"] = [{"name": u.name, "api_keys": safe(lambda u=u: len(ident.list_api_keys(u.id).data), "?")} for u in users]
else: out["users"] = users
out["groups"] = safe(lambda: [g.name for g in ident.list_groups(ten).data])
out["policies"] = safe(lambda: [p.name for p in ident.list_policies(ten).data])
net = oci.core.VirtualNetworkClient(cfg); comp_client = oci.core.ComputeClient(cfg); bs = oci.core.BlockstorageClient(cfg)
vcns = safe(lambda: net.list_vcns(ten).data, [])
if isinstance(vcns, list):
    vinfo = []
    for v in vcns:
        subs = safe(lambda v=v: net.list_subnets(ten, vcn_id=v.id).data, [])
        vinfo.append({"name": v.display_name, "cidr": v.cidr_blocks, "ipv6": v.ipv6_cidr_blocks,
                      "subnets": len(subs) if isinstance(subs, list) else subs})
    out["vcns"] = vinfo
else: out["vcns"] = vcns
insts = safe(lambda: comp_client.list_instances(ten).data, [])
if isinstance(insts, list):
    ilist = []
    for i in insts:
        if i.lifecycle_state == "TERMINATED": continue
        ip = safe(lambda i=i: comp_client.list_vnic_attachments(ten, instance_id=i.id).data, [])
        ilist.append({"name": i.display_name, "shape": i.shape, "state": i.lifecycle_state, "ad": i.availability_domain})
    out["instances"] = ilist
else: out["instances"] = insts
bvs = safe(lambda: bs.list_boot_volumes(ten, availability_domain=None).data if False else None)
out["boot_volumes_by_ad"] = {}
for ad in safe(lambda: [a.name for a in ident.list_availability_domains(ten).data], []):
    bv = safe(lambda ad=ad: bs.list_boot_volumes(ten, availability_domain=ad).data, [])
    if isinstance(bv, list) and bv:
        out["boot_volumes_by_ad"][ad] = [{"name": b.display_name, "gb": b.size_in_gbs, "state": b.lifecycle_state} for b in bv if b.lifecycle_state != "TERMINATED"]
    vol = safe(lambda ad=ad: bs.list_volumes(ten, availability_domain=ad).data, [])
    if isinstance(vol, list) and vol:
        out.setdefault("block_volumes", []).extend([{"name": v.display_name, "gb": v.size_in_gbs} for v in vol if v.lifecycle_state != "TERMINATED"])
out["reserved_ips"] = safe(lambda: [ip.display_name for ip in net.list_public_ips("REGION", ten).data])
try:
    os_client = oci.object_storage.ObjectStorageClient(cfg)
    ns = os_client.get_namespace().data
    out["os_namespace"] = ns
    out["buckets"] = [b.name for b in os_client.list_buckets(ns, ten).data]
except Exception as e:
    out["buckets"] = f"<{type(e).__name__}>"
print(json.dumps(out, ensure_ascii=False, indent=1))
