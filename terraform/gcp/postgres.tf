module "postgres" {
  source   = "./modules/postgres"
  for_each = local.instances

  name                   = "${local.name_prefix}-${each.key}"
  project                = var.gcp_project
  region                 = var.region
  postgres_major         = local.postgres_major
  tier                   = each.value.tier
  storage_gb             = each.value.storage_gb
  max_connections        = each.value.max_connections
  log_line_prefix        = each.value.log_line_prefix
  network_id             = google_compute_network.this.id
  public_cidrs           = var.database_public_cidrs
  deletion_protection    = var.environment == "prod" && !var.destroying
  admin_password         = ephemeral.random_password.admin[each.key].result
  admin_password_version = each.value.password_version
  labels                 = local.labels

  # An instance gets its private address through the connection, which its arguments do not name.
  depends_on = [google_service_networking_connection.databases]
}
