import oci, json
cfg = oci.config.from_file("/oci/config", "neibtak"); comp=cfg["tenancy"]
net = oci.core.VirtualNetworkClient(cfg); compute = oci.core.ComputeClient(cfg)
inst = [i for i in compute.list_instances(comp).data if i.lifecycle_state=="RUNNING"][0]
att = compute.list_vnic_attachments(comp, instance_id=inst.id).data[0]
existing = net.list_ipv6s(vnic_id=att.vnic_id).data
if existing:
    print("ipv6 already:", [x.ip_address for x in existing])
else:
    ip6 = net.create_ipv6(create_ipv6_details=oci.core.models.CreateIpv6Details(vnic_id=att.vnic_id, display_name="amd-fra-1-v6")).data
    print("ipv6 created:", ip6.ip_address, ip6.lifecycle_state)
