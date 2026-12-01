import oci
cfg = oci.config.from_file("/oci/config", "neibtak"); comp=cfg["tenancy"]
net = oci.core.VirtualNetworkClient(cfg)
vcn = [v for v in net.list_vcns(comp).data if v.lifecycle_state=="AVAILABLE"][0]
sl = net.get_security_list(vcn.default_security_list_id).data
print("egress before:", [(r.protocol, r.destination) for r in sl.egress_security_rules])
if not any(r.destination=="::/0" for r in sl.egress_security_rules):
    egress = list(sl.egress_security_rules) + [oci.core.models.EgressSecurityRule(protocol="all", destination="::/0", destination_type="CIDR_BLOCK")]
    net.update_security_list(sl.id, oci.core.models.UpdateSecurityListDetails(ingress_security_rules=sl.ingress_security_rules, egress_security_rules=egress))
    print("egress ::/0 added")
else:
    print("already present")
