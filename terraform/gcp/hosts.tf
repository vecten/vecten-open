module "host" {
  source   = "./modules/host"
  for_each = local.host_components

  name                   = "${local.name_prefix}-${each.key}"
  project                = var.gcp_project
  region                 = var.region
  machine_type           = local.host_instance_types[each.key]
  subnetwork_id          = google_compute_subnetwork.hosts.id
  service_account        = var.host_accounts[each.key].host
  root_volume_size_gb    = var.root_volume_size_gb
  compose_plugin_version = local.compose_plugin_version
  buildx_plugin_version  = local.buildx_plugin_version
  certbot_image          = local.certbot_image
  labels                 = merge(local.labels, { "vecten_host" = each.key })
}
