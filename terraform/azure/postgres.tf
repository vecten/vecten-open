# One zone per environment, linked to its network, through which the hosts resolve each
# server's FQDN to its private endpoint. On these two resource types Azure drops every tag
# whose name holds a colon, so they carry none and are found through the environment's
# resource group.
resource "azurerm_private_dns_zone" "postgres" {
  name                = "privatelink.postgres.database.azure.com"
  resource_group_name = var.resource_group_name
}

resource "azurerm_private_dns_zone_virtual_network_link" "postgres" {
  name                  = local.name_prefix
  resource_group_name   = var.resource_group_name
  private_dns_zone_name = azurerm_private_dns_zone.postgres.name
  virtual_network_id    = azurerm_virtual_network.this.id
}

module "postgres" {
  source   = "./modules/postgres"
  for_each = local.instances

  # At most 63 characters, so the prefix gives way to the key and the suffix.
  name                   = "${trim(substr(local.name_prefix, 0, 63 - length(each.key) - 8), "-")}-${each.key}-${local.server_suffix}"
  resource_group_name    = var.resource_group_name
  location               = var.region
  postgres_version       = local.postgres_major
  sku_name               = each.value.sku_name
  storage_gb             = each.value.storage_gb
  admin_password         = ephemeral.random_password.admin[each.key].result
  admin_password_version = each.value.password_version
  public_cidrs           = var.database_public_cidrs
  log_line_prefix        = each.value.log_line_prefix
  endpoint_subnet_id     = azurerm_subnet.endpoints.id
  private_dns_zone_id    = azurerm_private_dns_zone.postgres.id
  tags                   = local.tags
}
