import oci, json
for profile in ["neibtak","zhangsanfeng"]:
    cfg = oci.config.from_file("/oci/config", profile)
    ident = oci.identity.IdentityClient(cfg); tenancy=cfg["tenancy"]
    ads = ident.list_availability_domains(tenancy).data
    print(profile, "ADs:", [a.name for a in ads], flush=True)
    compute = oci.core.ComputeClient(cfg); net = oci.core.VirtualNetworkClient(cfg)
    insts=[(i.display_name,i.shape,i.lifecycle_state) for i in compute.list_instances(tenancy).data if i.lifecycle_state!="TERMINATED"]
    print(profile, "instances:", insts, flush=True)
    for v in net.list_vcns(tenancy).data:
        if v.lifecycle_state=="AVAILABLE":
            subs=net.list_subnets(tenancy, vcn_id=v.id).data
            print(profile, "vcn:", v.display_name, v.id, "subnets:", [(s.display_name,s.id,s.prohibit_public_ip_on_vnic) for s in subs], flush=True)
    imgs = compute.list_images(tenancy, shape="VM.Standard.E2.1.Micro", operating_system="Canonical Ubuntu", sort_by="TIMECREATED", sort_order="DESC", limit=5).data
    print(profile, "E2 ubuntu images:", [(im.display_name, im.id) for im in imgs], flush=True)
