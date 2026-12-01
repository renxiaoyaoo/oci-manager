import oci, json, time
from oci.core.models import *
cfg = oci.config.from_file("/oci/config", "neibtak"); comp=cfg["tenancy"]
net = oci.core.VirtualNetworkClient(cfg); compute = oci.core.ComputeClient(cfg)
print("AddVcnIpv6CidrDetails fields:", list(AddVcnIpv6CidrDetails().swagger_types.keys()), flush=True)
vcn = [v for v in net.list_vcns(comp).data if v.lifecycle_state=="AVAILABLE"][0]
if not vcn.ipv6_cidr_blocks:
    d = AddVcnIpv6CidrDetails(is_oracle_gua_allocation_enabled=True)
    net.add_ipv6_vcn_cidr(vcn.id, add_vcn_ipv6_cidr_details=d)
    for _ in range(20):
        time.sleep(6); vcn = net.get_vcn(vcn.id).data
        if vcn.ipv6_cidr_blocks: break
print("vcn ipv6 blocks:", vcn.ipv6_cidr_blocks, flush=True)
vcn_prefix = vcn.ipv6_cidr_blocks[0]  # /56 from Oracle
subnet = net.list_subnets(comp, vcn_id=vcn.id).data[0]
if not subnet.ipv6_cidr_block:
    sub_prefix = vcn_prefix.split("/")[0].rsplit(":",2)[0] + ":0:0:0/64" if False else None
    # take first /64: zero out beyond /56 boundary simply: use prefix base and set subnet bits
    import ipaddress
    net56 = ipaddress.IPv6Network(vcn_prefix)
    first64 = list(net56.subnets(new_prefix=64))[0]
    net.add_ipv6_subnet_cidr(subnet.id, add_subnet_ipv6_cidr_details=AddSubnetIpv6CidrDetails(ipv6_cidr_block=str(first64)))
    for _ in range(20):
        time.sleep(6); subnet = net.get_subnet(subnet.id).data
        if subnet.ipv6_cidr_block: break
print("subnet ipv6:", subnet.ipv6_cidr_block, flush=True)
# route ::/0 -> IGW
igws = net.list_internet_gateways(comp, vcn_id=vcn.id).data
igw = igws[0]
rt = net.get_route_table(vcn.default_route_table_id).data
if not any(r.destination=="::/0" for r in (rt.route_rules or [])):
    rules = list(rt.route_rules or []) + [RouteRule(destination="::/0", destination_type="CIDR_BLOCK", network_entity_id=igw.id)]
    net.update_route_table(rt.id, UpdateRouteTableDetails(route_rules=rules))
    print("route ::/0 added", flush=True)
# security list: add v4+v6 ingress for ports if missing
sl = net.get_security_list(vcn.default_security_list_id).data
def has_rule(rules, proto, port, source):
    for r in rules or []:
        if str(r.protocol)!=str(proto) or r.source!=source: continue
        if port is None: return True
        o = r.tcp_options or r.udp_options
        if o and o.destination_port_range and o.destination_port_range.min<=port<=o.destination_port_range.max: return True
    return False
ingress = list(sl.ingress_security_rules or [])
adds=[]
for src in ["0.0.0.0/0", "::/0"]:
    for proto, port, kind in [("6",22,"tcp"),("6",443,"tcp"),("17",443,"udp"),("6",8443,"tcp"),("6",2096,"tcp")]:
        if not has_rule(ingress, proto, port, src):
            opts = TcpOptions(destination_port_range=PortRange(min=port,max=port)) if kind=="tcp" else UdpOptions(destination_port_range=PortRange(min=port,max=port))
            adds.append(IngressSecurityRule(protocol=proto, source=src, source_type="CIDR_BLOCK", tcp_options=opts if kind=="tcp" else None, udp_options=opts if kind=="udp" else None))
if adds:
    net.update_security_list(sl.id, UpdateSecurityListDetails(ingress_security_rules=ingress+adds, egress_security_rules=sl.egress_security_rules))
    print("security list rules added:", len(adds), flush=True)
else:
    print("security list already complete", flush=True)
# assign IPv6 to the instance VNIC
insts = [i for i in compute.list_instances(comp).data if i.lifecycle_state=="RUNNING"]
inst = insts[0]
att = compute.list_vnic_attachments(comp, instance_id=inst.id).data[0]
existing6 = net.list_ipv6s(comp, vnic_id=att.vnic_id).data
if existing6:
    print("ipv6 already:", [x.ip_address for x in existing6], flush=True)
else:
    ip6 = net.create_ipv6(CreateIpv6Details(vnic_id=att.vnic_id, display_name="amd-fra-1-v6")).data
    print("ipv6 created:", ip6.ip_address, ip6.lifecycle_state, flush=True)
