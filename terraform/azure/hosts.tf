module "host" {
  source   = "./modules/host"
  for_each = local.host_components

  name                   = "${local.name_prefix}-${each.key}"
  resource_group_name    = var.resource_group_name
  location               = var.region
  vm_size                = local.host_instance_types[each.key]
  subnet_id              = azurerm_subnet.hosts.id
  os_disk_size_gb        = var.root_volume_size_gb
  compose_plugin_version = local.compose_plugin_version
  buildx_plugin_version  = local.buildx_plugin_version
  certbot_image          = local.certbot_image
  postgres_major         = local.postgres_major
  tags                   = merge(local.tags, { "vecten:host" = each.key })
}
