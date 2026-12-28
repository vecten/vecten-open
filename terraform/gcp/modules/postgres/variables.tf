variable "name" {
  description = "Instance name."
  type        = string
}

variable "project" {
  description = "Google Cloud project of the instance."
  type        = string
}

variable "region" {
  description = "Google Cloud region."
  type        = string
}

variable "postgres_major" {
  description = "Postgres major version."
  type        = string
}

variable "tier" {
  description = "Cloud SQL Enterprise tier, as db-custom-1-3840."
  type        = string
}

variable "storage_gb" {
  description = "Starting storage in GB; auto-resize raises it."
  type        = number
}

variable "max_connections" {
  description = "max_connections flag, the connection budget of the tier."
  type        = number
}

variable "log_line_prefix" {
  description = "log_line_prefix flag, or null to keep the engine's."
  type        = string
  default     = null
}

variable "network_id" {
  description = "Network the instance gets its private address in."
  type        = string
}

variable "public_cidrs" {
  description = "CIDRs the public address admits; empty keeps the instance without one."
  type        = list(string)
}

variable "deletion_protection" {
  description = "Whether Google refuses to delete the instance."
  type        = bool
}

variable "admin_password" {
  description = "Password of vecten_admin, taken only through the write-only argument."
  type        = string
  sensitive   = true
  ephemeral   = true
}

variable "admin_password_version" {
  description = "Version of admin_password; a new version sets the password again."
  type        = number
}

variable "labels" {
  description = "Labels on the instance."
  type        = map(string)
}
