variable "name" {
  description = "Name of the VM, its boot disk and its address."
  type        = string
}

variable "project" {
  description = "Google Cloud project of the VM."
  type        = string
}

variable "region" {
  description = "Google Cloud region; the VM and its disk are in its zone b."
  type        = string
}

variable "machine_type" {
  description = "Compute Engine machine type, x86_64, that takes a balanced persistent disk."
  type        = string
}

variable "subnetwork_id" {
  description = "Subnetwork of the VM's network interface."
  type        = string
}

variable "service_account" {
  description = "Address of the host account attached to the VM."
  type        = string
}

variable "root_volume_size_gb" {
  description = "Size in GB of the boot disk, which holds the images and the named volumes."
  type        = number
}

variable "compose_plugin_version" {
  description = "Docker Compose plugin version user data installs."
  type        = string
}

variable "buildx_plugin_version" {
  description = "Docker buildx plugin version user data installs."
  type        = string
}

variable "certbot_image" {
  description = "certbot image the renewal timer runs."
  type        = string
}

variable "watch_config" {
  description = "What the watcher reads on every run, and the guard before any release exists on the VM: cloud, host, components, bucket, region, project, secret prefix and runtime account."
  type = object({
    cloud           = string
    host            = string
    components      = list(string)
    bucket          = string
    region          = string
    project_id      = string
    secret_prefix   = string
    runtime_account = string
  })
}

variable "labels" {
  description = "Labels on the VM, its disk and its address."
  type        = map(string)
}
