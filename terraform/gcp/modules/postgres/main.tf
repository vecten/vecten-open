locals {
  database_flags = merge(
    { max_connections = tostring(var.max_connections) },
    var.log_line_prefix == null ? {} : { log_line_prefix = var.log_line_prefix },
  )
}

resource "google_sql_database_instance" "this" {
  name             = var.name
  project          = var.project
  region           = var.region
  database_version = "POSTGRES_${var.postgres_major}"
  # Google's own protection below guards the instance against every caller; this one would
  # guard it against Terraform only, and vecten destroy could not lift it without an apply.
  deletion_protection = false

  settings {
    tier = var.tier
    # PostgreSQL 16 and later default to Enterprise Plus, which refuses these tiers.
    edition                     = "ENTERPRISE"
    availability_type           = "ZONAL"
    disk_type                   = "PD_SSD"
    disk_size                   = var.storage_gb
    disk_autoresize             = true
    deletion_protection_enabled = var.deletion_protection
    # The backups vecten destroy takes must outlive the instance.
    retain_backups_on_delete = true
    user_labels              = var.labels

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7

      backup_retention_settings {
        retained_backups = 7
        retention_unit   = "COUNT"
      }
    }

    ip_configuration {
      private_network = var.network_id
      ipv4_enabled    = length(var.public_cidrs) > 0
      ssl_mode        = "ENCRYPTED_ONLY"
      # The shared authority's published bundle verifies both addresses by name.
      server_ca_mode = "GOOGLE_MANAGED_CAS_CA"

      dynamic "authorized_networks" {
        for_each = toset(var.public_cidrs)

        content {
          name  = "vecten-${replace(replace(authorized_networks.value, ".", "-"), "/", "-")}"
          value = authorized_networks.value
        }
      }
    }

    dynamic "database_flags" {
      for_each = local.database_flags

      content {
        name  = database_flags.key
        value = database_flags.value
      }
    }
  }

  # Auto-resize raises the disk past storage_gb, and the provider replaces an instance asked
  # for less than it holds.
  lifecycle {
    ignore_changes = [settings[0].disk_size]
  }
}

# A user made through the API holds cloudsqlsuperuser. The password arrives write-only and never
# reaches state. PostgreSQL refuses to drop a role that owns objects, so destroy leaves the
# user to go with its instance.
resource "google_sql_user" "admin" {
  name                = "vecten_admin"
  project             = var.project
  instance            = google_sql_database_instance.this.name
  password_wo         = var.admin_password
  password_wo_version = var.admin_password_version
  deletion_policy     = "ABANDON"

  # A replaced instance keeps its name, so nothing else here would show that its user is gone.
  lifecycle {
    replace_triggered_by = [google_sql_database_instance.this.id]
  }
}
