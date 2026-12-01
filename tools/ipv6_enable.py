import oci, json, time
cfg = oci.config.from_file("/oci/config", "neibtak"); comp=cfg["tenancy"]
net = oci.core.VirtualNetworkClient(cfg)
vcn = [v for v in net.list_vcns(comp).data if v.lifecycle_state=="AVAILABLE"][0]
print("vcn ipv6_cidr_blocks:", vcn.ipv6_cidr_blocks, "ipv6_public_cidr_block:", getattr(vcn, "ipv6_public_cidr_block", None), flush=True)
if not vcn.ipv6_cidr_blocks:
    # Request Oracle-allocated IPv6 prefix (BYOIP style assign via update with placeholder is not possible; use assign_ipv6_cidr_block if supported by SDK model)
    try:
        upd = oci.core.models.UpdateVcnDetails(ipv6_cidr_blocks=[])
        print("attempting update via vcn add_ipv6_cidr...")
    except Exception as e:
        print(e)
    # SDK has add_ipv6_cidr operation on VirtualNetworkClient
    print("has add_ipv6_cidr:", hasattr(net, "add_ipv6_cidr"), flush=True)
    if hasattr(net, "add_ipv6_cidr"):
        r = net.add_ipv6_cidr(vcn.id, oci.core.models.AddIpv6CidrDetails(byoipv6_cidr_block=None, ipv6_cidr_block=None, is_oracle_gua_allocation_enabled=True, byoipv6_cidr_detail=None) if False else oci.core.models.AddIpv6CidrDetails(is_oracle_gua_allocation_enabled=True))
        print("add result:", r.data.ipv6_cidr_blocks if hasattr(r.data, "ipv6_cidr_blocks") else r.data, flush=True)
    vcn = net.get_vcn(vcn.id).data
    print("after: ipv6_cidr_blocks:", vcn.ipv6_cidr_blocks, flush=True)
