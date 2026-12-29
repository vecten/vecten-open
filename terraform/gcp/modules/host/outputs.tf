output "name" {
  description = "VM name."
  value       = google_compute_instance.this.name
}

output "instance_id" {
  description = "VM self link."
  value       = google_compute_instance.this.self_link
}

output "public_ip" {
  description = "Static public IP the hostnames point at."
  value       = google_compute_address.this.address
}

output "settings" {
  description = "Configuration the module tests assert."
  value = {
    machine_type        = google_compute_instance.this.machine_type
    zone                = google_compute_instance.this.zone
    labels              = google_compute_instance.this.labels
    disk_labels         = google_compute_disk.boot.labels
    address_labels      = google_compute_address.this.labels
    address_region      = google_compute_address.this.region
    service_accounts    = [for a in google_compute_instance.this.service_account : a.email]
    disk_gb             = google_compute_disk.boot.size
    disk_type           = google_compute_disk.boot.type
    keeps_disk          = !google_compute_instance.this.boot_disk[0].auto_delete
    watch_config        = var.watch_config
    metadata            = google_compute_instance.this.metadata
    network_interfaces  = length(google_compute_instance.this.network_interface)
    secure_boot         = google_compute_instance.this.shielded_instance_config[0].enable_secure_boot
    resizes_by_stopping = google_compute_instance.this.allow_stopping_for_update
  }
}
