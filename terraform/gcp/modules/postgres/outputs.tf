output "id" {
  description = "Instance resource ID."
  value       = google_sql_database_instance.this.id
}

output "name" {
  description = "Instance name."
  value       = google_sql_database_instance.this.name
}

# Google returns the name with a trailing dot, and the certificate carries it that way, so a
# client that drops the dot is refused.
output "host" {
  description = "Name in the server certificate for the private address, its trailing dot included. It resolves nowhere by itself."
  value = one([
    for d in google_sql_database_instance.this.dns_names : d.name
    if d.connection_type == "PRIVATE_SERVICES_ACCESS"
  ])
}

output "address" {
  description = "Private address inside the network."
  value       = google_sql_database_instance.this.private_ip_address
}

output "port" {
  description = "Postgres port."
  value       = 5432
}

output "user_name" {
  description = "Admin login."
  value       = google_sql_user.admin.name
}

output "admin_password_version" {
  description = "Version of the write-only admin password."
  value       = google_sql_user.admin.password_wo_version
}

output "settings" {
  description = "Configuration the module tests assert."
  value = {
    version                  = google_sql_database_instance.this.database_version
    tier                     = google_sql_database_instance.this.settings[0].tier
    edition                  = google_sql_database_instance.this.settings[0].edition
    storage_gb               = google_sql_database_instance.this.settings[0].disk_size
    autoresize               = google_sql_database_instance.this.settings[0].disk_autoresize
    deletion_protection      = google_sql_database_instance.this.settings[0].deletion_protection_enabled
    retain_backups_on_delete = google_sql_database_instance.this.settings[0].retain_backups_on_delete
    labels                   = google_sql_database_instance.this.settings[0].user_labels
    backup = {
      enabled                = google_sql_database_instance.this.settings[0].backup_configuration[0].enabled
      point_in_time_recovery = google_sql_database_instance.this.settings[0].backup_configuration[0].point_in_time_recovery_enabled
      log_days               = google_sql_database_instance.this.settings[0].backup_configuration[0].transaction_log_retention_days
      retained               = google_sql_database_instance.this.settings[0].backup_configuration[0].backup_retention_settings[0].retained_backups
    }
    public         = google_sql_database_instance.this.settings[0].ip_configuration[0].ipv4_enabled
    ssl_mode       = google_sql_database_instance.this.settings[0].ip_configuration[0].ssl_mode
    server_ca_mode = google_sql_database_instance.this.settings[0].ip_configuration[0].server_ca_mode
    admitted       = [for n in google_sql_database_instance.this.settings[0].ip_configuration[0].authorized_networks : n.value]
    flags          = tomap({ for f in google_sql_database_instance.this.settings[0].database_flags : f.name => f.value })
  }
}
