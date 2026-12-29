locals {
  # Every region has a zone b; some have no zone a.
  zone = "${var.region}-b"

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    compose_plugin_version = var.compose_plugin_version
    buildx_plugin_version  = var.buildx_plugin_version
    certbot_image          = var.certbot_image
    agent_gzip_base64      = base64gzip(file("${path.module}/agent/apply.py"))
    watch_config           = jsonencode(var.watch_config)
  })
}

resource "google_compute_address" "this" {
  name    = var.name
  project = var.project
  region  = var.region
  labels  = var.labels
}

# A disk of its own grows in place; one declared inside the instance is replaced with it when
# the size changes, and the named volumes with it.
resource "google_compute_disk" "boot" {
  name    = var.name
  project = var.project
  zone    = local.zone
  type    = "pd-balanced"
  size    = var.root_volume_size_gb
  image   = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
  labels  = var.labels

  # The family names a newer image every few weeks, and a changed image replaces the disk.
  lifecycle {
    ignore_changes = [image]
  }
}

# The VM runs as the host account, which only the root-owned agent may use. The scope is the
# widest because the account's own bindings are the limit.
resource "google_compute_instance" "this" {
  name                      = var.name
  project                   = var.project
  zone                      = local.zone
  machine_type              = var.machine_type
  labels                    = var.labels
  allow_stopping_for_update = true

  boot_disk {
    source      = google_compute_disk.boot.self_link
    auto_delete = false
  }

  network_interface {
    subnetwork = var.subnetwork_id

    access_config {
      nat_ip = google_compute_address.this.address
    }
  }

  service_account {
    email  = var.service_account
    scopes = ["cloud-platform"]
  }

  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  # Metadata lands in state and is readable on the VM, so it holds no credential. cloud-init
  # reads user-data at first boot only, so the watcher reads vecten-watch on every run. The
  # other three keep project-wide SSH keys and the serial console from opening a login.
  metadata = {
    user-data              = local.user_data
    vecten-watch           = jsonencode(var.watch_config)
    enable-oslogin         = "TRUE"
    block-project-ssh-keys = "TRUE"
    serial-port-enable     = "FALSE"
  }
}
