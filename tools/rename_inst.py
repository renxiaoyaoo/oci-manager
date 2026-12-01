import oci
cfg = oci.config.from_file("/oci/config", "neibtak"); comp=cfg["tenancy"]
c = oci.core.ComputeClient(cfg)
inst = [i for i in c.list_instances(comp).data if i.lifecycle_state=="RUNNING"][0]
c.update_instance(inst.id, oci.core.models.UpdateInstanceDetails(display_name="fra-1"))
print("oci display name ->", c.get_instance(inst.id).data.display_name)
