# One network for the hosts and the database instances' private addresses. The firewall
# filters traffic from outside the network only, so inside it every host reaches every
# instance; the database credentials are the gate.
resource "google_compute_network" "this" {
  name                    = local.name_prefix
  project                 = var.gcp_project
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "hosts" {
  name          = "${local.name_prefix}-hosts"
  project       = var.gcp_project
  region        = var.region
  network       = google_compute_network.this.id
  ip_cidr_range = "10.20.1.0/24"
}

# Port 80 serves only the certificate challenge and a redirect; 22 stays closed, because the
# hosts pull what they ship. A network of this kind denies whatever no rule admits.
resource "google_compute_firewall" "web" {
  name          = "${local.name_prefix}-web"
  project       = var.gcp_project
  network       = google_compute_network.this.id
  direction     = "INGRESS"
  source_ranges = ["0.0.0.0/0"]

  allow {
    protocol = "tcp"
    ports    = ["80", "443"]
  }
}

# The range Google places the database instances' private addresses in.
resource "google_compute_global_address" "databases" {
  name          = "${local.name_prefix}-databases"
  project       = var.gcp_project
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  address       = "10.20.16.0"
  prefix_length = 20
  network       = google_compute_network.this.id
  labels        = local.labels
}

# Google refuses to delete the connection for a while after the instances are gone, so destroy
# leaves it and deletes the network, which takes the connection with it.
resource "google_service_networking_connection" "databases" {
  network                 = google_compute_network.this.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.databases.name]
  deletion_policy         = "ABANDON"
}
