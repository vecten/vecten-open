variable "name" {
  description = "VM name and the prefix of its NIC, IP, disk and identity."
  type        = string
}

variable "resource_group_name" {
  description = "Resource group the VM and its parts sit in."
  type        = string
}

variable "location" {
  description = "Azure region."
  type        = string
}

variable "vm_size" {
  description = "Azure VM size, x86_64."
  type        = string
}

variable "subnet_id" {
  description = "Subnet of the VM's network interface."
  type        = string
}

variable "os_disk_size_gb" {
  description = "Size of the OS disk in GB."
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

variable "postgres_major" {
  description = "Major version of the Postgres client user data installs."
  type        = string
}

variable "tags" {
  description = "Tags on every resource of the host."
  type        = map(string)
}
