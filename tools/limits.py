import oci
for profile in ["renxiaoyao","zhangsanfeng"]:
    cfg = oci.config.from_file("/oci/config", profile)
    lim = oci.limits.LimitsClient(cfg)
    print("==", profile)
    try:
        vals = lim.list_limit_values(cfg["tenancy"], service_name="compute").data
        for v in vals:
            if "a1" in (v.name or "").lower() or "ampere" in (v.name or "").lower():
                print(v.name, "limit=", v.value, "scope=", v.scope_type, "ad=", v.availability_domain)
    except Exception as e:
        print("err", e)
