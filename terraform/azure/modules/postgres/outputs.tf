output "id" {
  description = "Server resource ID."
  value       = azurerm_postgresql_flexible_server.this.id
}

output "name" {
  description = "Server name."
  value       = azurerm_postgresql_flexible_server.this.name
}

output "address" {
  description = "Server FQDN: the private endpoint inside the network, the public endpoint outside it."
  value       = azurerm_postgresql_flexible_server.this.fqdn
}

output "port" {
  description = "Postgres port."
  value       = 5432
}

output "user_name" {
  description = "Admin login."
  value       = azurerm_postgresql_flexible_server.this.administrator_login
}

output "version" {
  description = "Postgres major version."
  value       = azurerm_postgresql_flexible_server.this.version
}

output "sku_name" {
  description = "Flexible Server SKU."
  value       = azurerm_postgresql_flexible_server.this.sku_name
}

output "storage_mb" {
  description = "Starting storage in MB."
  value       = azurerm_postgresql_flexible_server.this.storage_mb
}

output "auto_grow_enabled" {
  description = "Whether storage grows on its own."
  value       = azurerm_postgresql_flexible_server.this.auto_grow_enabled
}

output "backup_retention_days" {
  description = "Days of automated backups."
  value       = azurerm_postgresql_flexible_server.this.backup_retention_days
}

output "public_network_access_enabled" {
  description = "Whether the public endpoint is open."
  value       = azurerm_postgresql_flexible_server.this.public_network_access_enabled
}

output "firewall_rules" {
  description = "Per admitted CIDR, the first and last address of its rule."
  value       = { for c, r in azurerm_postgresql_flexible_server_firewall_rule.public : c => { start = r.start_ip_address, end = r.end_ip_address } }
}

output "log_line_prefix" {
  description = "log_line_prefix set on the server, or null for the engine's."
  value       = one(azurerm_postgresql_flexible_server_configuration.log_line_prefix[*].value)
}

output "admin_password_version" {
  description = "Version of the write-only admin password."
  value       = azurerm_postgresql_flexible_server.this.administrator_password_wo_version
}

output "endpoint_subnet_id" {
  description = "Subnet of the private endpoint."
  value       = var.endpoint_subnet_id
}

output "tags" {
  description = "Tags on the server."
  value       = azurerm_postgresql_flexible_server.this.tags
}
