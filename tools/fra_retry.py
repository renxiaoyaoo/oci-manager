import oci, json, time, pathlib
keys = pathlib.Path("/data/ssh_keys.txt").read_text().strip()
cfg = oci.config.from_file("/oci/config", "neibtak"); comp=cfg["tenancy"]
compute = oci.core.ComputeClient(cfg); net = oci.core.VirtualNetworkClient(cfg)
subnet = net.list_subnets(comp, vcn_id=[v for v in net.list_vcns(comp).data if v.lifecycle_state=="AVAILABLE"][0].id).data[0]
for ad in ["WKgU:EU-FRANKFURT-1-AD-1","WKgU:EU-FRANKFURT-1-AD-2","WKgU:EU-FRANKFURT-1-AD-3"]:
    details = oci.core.models.LaunchInstanceDetails(availability_domain=ad, compartment_id=comp, display_name="amd-fra-1", shape="VM.Standard.E2.1.Micro",
        source_details=oci.core.models.InstanceSourceViaImageDetails(image_id="ocid1.image.oc1.eu-frankfurt-1.aaaaaaaaetokpfdlroufrdqeyp44m35lk6hk6g7xodpo7x7wrjwrxa4crdta", boot_volume_size_in_gbs=50),
        create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnet.id, assign_public_ip=True, display_name="amd-fra-1-vnic"),
        metadata={"ssh_authorized_keys": keys})
    try:
        inst = compute.launch_instance(details).data
        print("launched", ad, inst.id, flush=True)
        for _ in range(30):
            time.sleep(10); cur = compute.get_instance(inst.id).data
            if cur.lifecycle_state=="RUNNING":
                atts = compute.list_vnic_attachments(comp, instance_id=inst.id).data
                ip = net.get_vnic(atts[0].vnic_id).data.public_ip if atts else None
                print("RESULT", json.dumps({"name":"amd-fra-1","state":"RUNNING","public_ip":ip,"ad":ad}), flush=True); break
        break
    except oci.exceptions.ServiceError as e:
        print(ad, "failed", e.status, e.code, e.message, flush=True)
