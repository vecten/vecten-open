locals {
  public = length(var.public_cidrs) > 0
  firewall_rules = {
    for c in var.public_cidrs : c => { start = cidrhost(c, 0), end = cidrhost(c, -1) }
  }
}

# Created in public-access mode with public access off and reached through a private endpoint:
# a server joined to a subnet can never open a public endpoint, while this one opens and
# closes it in place when public_cidrs changes. The admin password arrives write-only and
# never reaches state.
resource "azurerm_postgresql_flexible_server" "this" {
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  version             = var.postgres_version
  sku_name            = var.sku_name

  storage_mb            = var.storage_gb * 1024
  auto_grow_enabled     = true
  backup_retention_days = 7

  public_network_access_enabled = local.public

  administrator_login               = "vecten_admin"
  administrator_password_wo         = var.admin_password
  administrator_password_wo_version = var.admin_password_version

  authentication {
    password_auth_enabled         = true
    active_directory_auth_enabled = false
  }

  tags = var.tags

  # Azure picks the availability zone at creation and reports it back. storage_gb is never
  # below what the server holds, since the provider replaces a server asked for less.
  lifecycle {
    ignore_changes = [zone]
  }
}

# A server refuses a second operation while one runs (ServerIsBusy). The provider serialises
# firewall rules and configurations on one server, but not the private endpoint, so these
# wait for it on create and go before it on destroy.
resource "azurerm_postgresql_flexible_server_firewall_rule" "public" {
  for_each = local.firewall_rules

  name             = "vecten-${replace(replace(each.key, ".", "-"), "/", "-")}"
  server_id        = azurerm_postgresql_flexible_server.this.id
  start_ip_address = each.value.start
  end_ip_address   = each.value.end

  depends_on = [azurerm_private_endpoint.this]
}

resource "azurerm_postgresql_flexible_server_configuration" "log_line_prefix" {
  count = var.log_line_prefix == null ? 0 : 1

  name      = "log_line_prefix"
  server_id = azurerm_postgresql_flexible_server.this.id
  value     = var.log_line_prefix

  depends_on = [azurerm_private_endpoint.this]
}

resource "azurerm_private_endpoint" "this" {
  name                = "${var.name}-endpoint"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.endpoint_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = var.name
    private_connection_resource_id = azurerm_postgresql_flexible_server.this.id
    subresource_names              = ["postgresqlServer"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "postgres"
    private_dns_zone_ids = [var.private_dns_zone_id]
  }
}
