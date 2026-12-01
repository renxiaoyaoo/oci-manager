import oci, json, time, pathlib, sys
keys = pathlib.Path("/data/ssh_keys.txt").read_text().strip()
def try_launch(profile, name, ads, subnet, image):
    cfg = oci.config.from_file("/oci/config", profile)
    compute = oci.core.ComputeClient(cfg); net = oci.core.VirtualNetworkClient(cfg); comp=cfg["tenancy"]
    existing=[i for i in compute.list_instances(comp).data if i.lifecycle_state not in ("TERMINATED",) and i.shape=="VM.Standard.E2.1.Micro"]
    if existing:
        print(profile, "already has micro:", existing[0].display_name, flush=True); return True
    for ad in ads:
        details = oci.core.models.LaunchInstanceDetails(
            availability_domain=ad, compartment_id=comp, display_name=name,
            shape="VM.Standard.E2.1.Micro",
            source_details=oci.core.models.InstanceSourceViaImageDetails(image_id=image, boot_volume_size_in_gbs=50),
            create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnet, assign_public_ip=True, display_name=name+"-vnic"),
            metadata={"ssh_authorized_keys": keys})
        try:
            inst = compute.launch_instance(details).data
            print(profile, "launched in", ad, inst.id, flush=True)
            for _ in range(30):
                time.sleep(10)
                cur = compute.get_instance(inst.id).data
                if cur.lifecycle_state=="RUNNING":
                    atts = compute.list_vnic_attachments(comp, instance_id=inst.id).data
                    ip = net.get_vnic(atts[0].vnic_id).data.public_ip if atts else None
                    print(profile, "RESULT", json.dumps({"name":name,"state":"RUNNING","public_ip":ip,"ad":ad}), flush=True); return True
            print(profile, "launched but not RUNNING yet", flush=True); return True
        except oci.exceptions.ServiceError as e:
            print(profile, ad, "failed", e.status, e.code, e.message, flush=True)
            if "Out of host capacity" in (e.message or ""): continue
            return False
    return False

# Frankfurt first (3 ADs)
cfg = oci.config.from_file("/oci/config", "neibtak"); comp=cfg["tenancy"]
net = oci.core.VirtualNetworkClient(cfg)
vcns=[v for v in net.list_vcns(comp).data if v.lifecycle_state=="AVAILABLE"]
if not vcns:
    vcn = net.create_vcn(oci.core.models.CreateVcnDetails(cidr_block="10.0.0.0/16", compartment_id=comp, display_name="vcn-fra-1", dns_label="vcnfra1")).data
    igw = net.create_internet_gateway(oci.core.models.CreateInternetGatewayDetails(compartment_id=comp, vcn_id=vcn.id, is_enabled=True, display_name="igw-fra-1")).data
    rt = net.get_route_table(vcn.default_route_table_id).data
    rules = list(rt.route_rules or []) + [oci.core.models.RouteRule(destination="0.0.0.0/0", destination_type="CIDR_BLOCK", network_entity_id=igw.id)]
    net.update_route_table(rt.id, oci.core.models.UpdateRouteTableDetails(route_rules=rules))
    subnet = net.create_subnet(oci.core.models.CreateSubnetDetails(compartment_id=comp, vcn_id=vcn.id, cidr_block="10.0.0.0/24", display_name="subnet-fra-1", dns_label="subnetfra1", prohibit_public_ip_on_vnic=False)).data
    print("FRA vcn/subnet created", subnet.id, flush=True)
else:
    subnet = net.list_subnets(comp, vcn_id=vcns[0].id).data[0]
    print("FRA existing subnet", subnet.id, flush=True)
ok_fra = try_launch("neibtak","amd-fra-1",["WKgU:EU-FRANKFURT-1-AD-1","WKgU:EU-FRANKFURT-1-AD-2","WKgU:EU-FRANKFURT-1-AD-3"], subnet.id,
 "ocid1.image.oc1.eu-frankfurt-1.aaaaaaaaetokpfdlroufrdqeyp44m35lk6hk6g7xodpo7x7wrjwrxa4crdta")
print("FRA done:", ok_fra, flush=True)
# Singapore AMD with retries (capacity is scarce there too)
for attempt in range(20):
    ok = try_launch("zhangsanfeng","amd-sg-1",["qxXE:AP-SINGAPORE-1-AD-1"],
     "ocid1.subnet.oc1.ap-singapore-1.aaaaaaaa65tmwcljsgmz5utcu4ixnlntbckeopqhh664hc6irvse7453v7ya",
     "ocid1.image.oc1.ap-singapore-1.aaaaaaaas47dfmzkdjsie46xji7xnsr2pmpzram57iilhxgj7az2pv3ekxgq")
    if ok: print("SG AMD done", flush=True); break
    print("SG AMD retry in 180s, attempt", attempt, flush=True); time.sleep(180)
