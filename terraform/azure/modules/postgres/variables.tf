variable "name" {
  description = "Server name, unique across Azure."
  type        = string
}

variable "resource_group_name" {
  description = "Resource group the server and its private endpoint sit in."
  type        = string
}

variable "location" {
  description = "Azure region."
  type        = string
}

variable "postgres_version" {
  description = "Postgres major version."
  type        = string
}

variable "sku_name" {
  description = "Flexible Server SKU, as B_Standard_B2s."
  type        = string
}

variable "storage_gb" {
  description = "Starting storage in GB; auto-grow raises it."
  type        = number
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

variable "public_cidrs" {
  description = "CIDRs the public endpoint admits; empty keeps public access off."
  type        = list(string)
}

variable "log_line_prefix" {
  description = "log_line_prefix to set, or null to keep the engine's."
  type        = string
  default     = null
}

variable "endpoint_subnet_id" {
  description = "Subnet of the private endpoint."
  type        = string
}

variable "private_dns_zone_id" {
  description = "privatelink.postgres.database.azure.com zone the endpoint registers in."
  type        = string
}

variable "tags" {
  description = "Tags on the server and its private endpoint."
  type        = map(string)
}
