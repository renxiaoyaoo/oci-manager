import oci, json, sys
for profile in ["zhangsanfeng","renxiaoyao"]:
    print("="*20, profile, flush=True)
    cfg = oci.config.from_file("/oci/config", profile)
    ident = oci.identity.IdentityClient(cfg)
    tenancy = cfg["tenancy"]
    try:
        regs = ident.list_region_subscriptions(tenancy).data
        print("regions:", [(r.region_name, r.is_home_region) for r in regs], flush=True)
    except Exception as e:
        print("regions err", e, flush=True)
    try:
        ads = ident.list_availability_domains(tenancy).data
        print("ADs:", [a.name for a in ads], flush=True)
    except Exception as e:
        print("AD err", e, flush=True)
    comps=[]
    try:
        comps = ident.list_compartments(tenancy, compartment_id_in_subtree=True).data
        comps = [c for c in comps if c.lifecycle_state=="ACTIVE"]
        print("compartments:", [(c.name, c.id) for c in comps], flush=True)
    except Exception as e:
        print("comp err", e, flush=True)
    compute = oci.core.ComputeClient(cfg)
    comp_ids=[tenancy]+[c.id for c in comps]
    insts=[]
    for cid in comp_ids:
        try:
            for i in compute.list_instances(cid).data:
                if i.lifecycle_state!="TERMINATED":
                    sc=i.shape_config
                    insts.append((i.display_name, i.shape, sc.ocpus if sc else None, sc.memory_in_gbs if sc else None, i.lifecycle_state, i.availability_domain))
        except Exception as e:
            print("inst list err", cid[:30], e)
    print("instances:", insts, flush=True)
    net = oci.core.VirtualNetworkClient(cfg)
    vcns=[]
    for cid in comp_ids:
        try:
            for v in net.list_vcns(cid).data:
                if v.lifecycle_state=="AVAILABLE":
                    subs = net.list_subnets(cid, vcn_id=v.id).data
                    vcns.append((v.display_name, v.id, cid, [(s.display_name, s.id, s.prohibit_public_ip_on_vnic) for s in subs]))
        except Exception as e:
            pass
    print("vcns:", json.dumps(vcns), flush=True)
    for osname in ["Canonical Ubuntu","Oracle Linux"]:
        try:
            imgs = compute.list_images(tenancy, shape="VM.Standard.A1.Flex", operating_system=osname, sort_by="TIMECREATED", sort_order="DESC", limit=3).data
            print(osname, [(im.display_name, im.id) for im in imgs], flush=True)
        except Exception as e:
            print("image err", osname, e, flush=True)
