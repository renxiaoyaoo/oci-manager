import oci, sys, json, datetime
profile = sys.argv[1]
cfg = oci.config.from_file("/oci/config", profile); ten = cfg["tenancy"]
out = {"profile": profile}
def safe(fn):
    try: return fn()
    except Exception as e: return f"<{type(e).__name__}: {str(e)[:100]}>"
res = {}
res["autonomous_dbs"] = safe(lambda: [d.display_name for d in oci.database.DatabaseClient(cfg).list_autonomous_databases(ten).data])
res["mysql_db_systems"] = safe(lambda: [d.display_name for d in oci.mysql.DbSystemClient(cfg).list_db_systems(ten).data])
res["vaults"] = safe(lambda: [v.display_name for v in oci.key_management.KmsVaultClient(cfg).list_vaults(ten).data])
res["load_balancers"] = safe(lambda: [l.display_name for l in oci.load_balancer.LoadBalancerClient(cfg).list_load_balancers(ten).data])
res["file_systems"] = safe(lambda: [f.display_name for f in oci.file_storage.FileStorageClient(cfg).list_file_systems(ten, oci.config.from_file("/oci/config", profile)["region"] and [a.name for a in oci.identity.IdentityClient(cfg).list_availability_domains(ten).data][0]).data])
res["oke_clusters"] = safe(lambda: [c.name for c in oci.container_engine.ContainerEngineClient(cfg).list_clusters(ten).data])
res["functions_apps"] = safe(lambda: [a.display_name for a in oci.functions.FunctionsManagementClient(cfg).list_applications(ten).data])
res["dns_zones"] = safe(lambda: [z.name for z in oci.dns.DnsClient(cfg).list_zones(ten).data])
res["email_senders"] = safe(lambda: [s.email_address for s in oci.email.EmailClient(cfg).list_senders(ten).data])
out["other_services"] = {k: v for k, v in res.items()}
def cost():
    ua = oci.usage_api.UsageapiClient(cfg)
    now = datetime.datetime.now(datetime.timezone.utc)
    end = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    start = (end - datetime.timedelta(days=1)).replace(day=1)
    req = oci.usage_api.models.RequestSummarizedUsagesDetails(tenant_id=ten, time_usage_started=start, time_usage_ended=end, granularity="MONTHLY", group_by=["service"], query_type="COST")
    items = ua.request_summarized_usages(req).data.items
    costs = {}
    for it in items:
        c = it.computed_amount or 0
        if c: costs[it.service] = round(costs.get(it.service, 0) + c, 4)
    return {"last_full_month": f"{start.date()}..{end.date()}", "by_service": costs if costs else "all zero", "currency": items[0].currency if items else None}
out["cost"] = safe(cost)
print(json.dumps(out, ensure_ascii=False, indent=1))
