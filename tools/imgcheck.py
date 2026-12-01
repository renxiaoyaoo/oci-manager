import oci
for profile in ["zhangsanfeng","renxiaoyao"]:
    cfg = oci.config.from_file("/oci/config", profile)
    compute = oci.core.ComputeClient(cfg)
    print("==", profile)
    try:
        imgs = compute.list_images(cfg["tenancy"], operating_system="Canonical Ubuntu", sort_by="TIMECREATED", sort_order="DESC", limit=50).data
        seen=set()
        for im in imgs:
            key=(im.operating_system_version, im.display_name)
            if "26" in (im.operating_system_version or "") or "26.04" in im.display_name:
                print("26:", im.display_name, im.operating_system_version, im.id)
            seen.add(im.operating_system_version)
        print("versions:", sorted(seen))
    except Exception as e:
        print("err", e)
