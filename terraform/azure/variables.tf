variable "environment" {
  description = "Environment name, the tfvars file stem (prod, staging, ...)."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9]*(-[a-z0-9]+)*$", var.environment)) && length(var.environment) <= 32 && var.environment != "local"
    error_message = "environment is lowercase letters, digits and hyphens, starting with a letter, with no hyphen at the end or next to another, at most 32 characters, and not local."
  }
}

variable "project_name" {
  description = "Project name from vecten.toml; the vecten:project tag carries it verbatim."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9_-]{0,62}$", var.project_name))
    error_message = "project_name starts with a lowercase letter and holds at most 63 of [a-z0-9_-], the rule vecten init applies."
  }
}

variable "domain" {
  description = "Domain under which airflow.<domain> and mcp.<domain> are issued."
  type        = string

  validation {
    condition     = var.domain == var.dns_zone || endswith(var.domain, ".${var.dns_zone}")
    error_message = "domain must be dns_zone or a name inside it."
  }
}

variable "dns_zone" {
  description = "Azure DNS zone that holds the records."
  type        = string
}

variable "region" {
  description = "Azure region of every resource, as a location name such as germanywestcentral."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9]+$", var.region))
    error_message = "region is an Azure location name such as germanywestcentral or polandcentral."
  }
}

# Part of the inputs every cloud module shares; on Azure bootstrap builds the federated
# credentials from it.
# tflint-ignore: terraform_unused_declarations
variable "github_repository" {
  description = "owner/name of the repository whose Actions deploy this environment."
  type        = string
}

variable "components" {
  description = "Components to deploy: platform, mcp or both."
  type        = list(string)

  validation {
    condition = (
      length(var.components) > 0
      && length(var.components) == length(distinct(var.components))
      && alltrue([for c in var.components : contains(["platform", "mcp"], c)])
    )
    error_message = "components is a non-empty list of distinct entries from: platform, mcp."
  }
}

# Set by `vecten deploy` from the hostnames vecten.toml binds.
variable "service_hostnames" {
  description = "Service hostname labels below domain (@ for domain itself), each mapped to the component whose host serves it."
  type        = map(string)
  default     = {}
  nullable    = false

  validation {
    condition     = alltrue([for label in keys(var.service_hostnames) : label == "@" || can(regex("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", label))])
    error_message = "service_hostnames labels are DNS labels of lowercase letters, digits and inner hyphens, or @ for the domain itself."
  }
  validation {
    condition     = alltrue([for label in keys(var.service_hostnames) : !contains(["airflow", "mcp", "www"], label) && !startswith(label, "_")])
    error_message = "service_hostnames labels airflow, mcp, www and labels starting with _ are reserved."
  }
  validation {
    # A second A record at a zone apex sits beside the zone owner's own website.
    condition     = !(contains(keys(var.service_hostnames), "@") && var.domain == var.dns_zone)
    error_message = "service_hostnames: @ is refused where domain is the DNS zone itself; choose a label."
  }
  validation {
    condition     = alltrue([for c in values(var.service_hostnames) : contains(var.components, c)])
    error_message = "service_hostnames components must be among components."
  }
}

variable "profile" {
  description = "standard runs one VM per component and separate state and warehouse instances; minimal runs one VM and one instance."
  type        = string

  validation {
    condition     = contains(["standard", "minimal"], var.profile)
    error_message = "profile must be standard or minimal."
  }
}

variable "size" {
  description = "Sizing tier of the MCP VM and the warehouse instance."
  type        = string

  validation {
    condition     = contains(keys(jsondecode(file("${path.module}/sizing.json")).tiers), var.size)
    error_message = "size must be one of the tiers in sizing.json: small, medium, large."
  }
}

variable "warehouse" {
  description = "Warehouse kind; a Postgres warehouse gets its own database instance under standard."
  type        = string

  validation {
    condition     = contains(["postgres", "snowflake"], var.warehouse)
    error_message = "warehouse must be postgres or snowflake."
  }
}

# One tfvars file feeds both the cloud root and the Snowflake root.
# tflint-ignore: terraform_unused_declarations
variable "snowflake_account" {
  description = "Snowflake ORG-ACCOUNT, read by the Snowflake root; the Azure module ignores it."
  type        = string
  default     = null
}

variable "platform_size" {
  description = "Sizing tier of the platform VM, which scales with concurrent syncs rather than users."
  type        = string
  default     = "small"
  nullable    = false

  validation {
    condition     = contains(keys(jsondecode(file("${path.module}/sizing.json")).tiers), var.platform_size)
    error_message = "platform_size must be one of the tiers in sizing.json: small, medium, large."
  }
}

variable "root_volume_size_gb" {
  description = "Size in GB of every VM's OS disk, which holds the images and the named volumes."
  type        = number
  default     = 30
  nullable    = false

  # A managed disk can grow but never shrink.
  validation {
    condition     = var.root_volume_size_gb >= 30 && floor(var.root_volume_size_gb) == var.root_volume_size_gb
    error_message = "root_volume_size_gb is a whole number of GB, at least 30."
  }
}

# Set by `vecten deploy` from Azure on every plan: storage auto-grow raises a server past what
# its tier asks, and the provider replaces a server asked for less than it holds.
variable "postgres_current_storage_gb" {
  description = "Storage in GB each existing Flexible Server holds now, keyed by state or warehouse; an absent key is a server still to create."
  type        = map(number)
  default     = {}
  nullable    = false

  validation {
    condition     = alltrue([for k in keys(var.postgres_current_storage_gb) : contains(["state", "warehouse"], k)])
    error_message = "postgres_current_storage_gb keys must be among: state, warehouse."
  }
}

variable "instance_type_overrides" {
  description = "VM sizes and Flexible Server SKUs that win over sizing.json, keyed by platform, mcp, main, state or warehouse."
  type        = map(string)
  default     = {}
  nullable    = false

  validation {
    condition     = alltrue([for k in keys(var.instance_type_overrides) : contains(["platform", "mcp", "main", "state", "warehouse"], k)])
    error_message = "instance_type_overrides keys must be among: platform, mcp, main, state, warehouse."
  }

  # User data installs the amd64 Compose and buildx builds; Azure's Arm sizes carry a p
  # after the family and core count, as Standard_D2ps_v6.
  validation {
    condition = alltrue([
      for k, t in var.instance_type_overrides :
      !can(regex("^Standard_[A-Z]+[0-9]+[a-z]*p[a-z]*_", t)) if contains(["platform", "mcp", "main"], k)
    ])
    error_message = "instance_type_overrides names an Arm VM size (such as Standard_D2ps_v6); vecten VMs need an x86_64 size such as Standard_D2as_v6."
  }
}

variable "database_public_cidrs" {
  description = "Explicit opt-in: CIDRs the instances' public endpoint admits. Empty keeps every instance reachable through its private endpoint only."
  type        = list(string)
  default     = []
  nullable    = false

  validation {
    # cidrhost also takes IPv6, which the rules built from this list do not, and a prefix
    # written as /00.
    condition = alltrue([
      for c in var.database_public_cidrs :
      can(regex("^[0-9.]+/[0-9]+$", c)) && can(cidrhost(c, 0)) && try(tonumber(split("/", c)[1]) > 0, false)
    ])
    error_message = "database_public_cidrs holds IPv4 CIDRs narrower than /0, such as 203.0.113.0/24."
  }
}

variable "log_line_prefix" {
  description = "log_line_prefix on every instance holding the warehouse database; %u and %a name the session user and the impersonated person."
  type        = string
  default     = "%m:%r:%u@%d:[%p]:%l:%e:%s:%v:%x:%c:%q%a:"
  nullable    = false
}

# Part of the inputs every cloud module shares; deleting the storage account deletes its blobs.
# tflint-ignore: terraform_unused_declarations
variable "destroying" {
  description = "Set by vecten destroy before terraform destroy; the Azure module needs nothing lifted."
  type        = bool
  default     = false
  nullable    = false
}

variable "resource_group_name" {
  description = "The environment's resource group, which bootstrap creates; every resource of this module sits in it."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9._()-]{1,90}$", var.resource_group_name)) && !endswith(var.resource_group_name, ".")
    error_message = "resource_group_name is an Azure resource group name: 1 to 90 letters, digits, ., _, -, ( and ), not ending in a period."
  }
}

variable "vault_prefix" {
  description = "Prefix of the five Key Vaults bootstrap creates, <vault_prefix>-<scope>; it is also the outputs' secret_prefix."
  type        = string

  # The longest vault name, <prefix>-platform, must fit Key Vault's 24 characters.
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{2,14}$", var.vault_prefix))
    error_message = "vault_prefix is 3 to 15 lowercase letters and digits, starting with a letter, as bootstrap records it."
  }
}

variable "storage_account_name" {
  description = "Name of the environment's storage account, which bootstrap chooses and this module creates."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]{9,24}$", var.storage_account_name))
    error_message = "storage_account_name is 9 to 24 lowercase letters and digits, as bootstrap records it."
  }
}

variable "dns_zone_resource_group" {
  description = "Resource group of the Azure DNS zone dns_zone, which bootstrap finds in the subscription."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9._()-]{1,90}$", var.dns_zone_resource_group)) && !endswith(var.dns_zone_resource_group, ".")
    error_message = "dns_zone_resource_group is an Azure resource group name."
  }
}

variable "state_admin_password_version" {
  description = "Version of the state instance's write-only admin password; raising it sets a new password and its secret together."
  type        = number
  default     = 1
  nullable    = false

  validation {
    condition     = var.state_admin_password_version >= 1 && floor(var.state_admin_password_version) == var.state_admin_password_version
    error_message = "state_admin_password_version is a whole number of at least 1."
  }
}

variable "warehouse_admin_password_version" {
  description = "Version of the warehouse instance's write-only admin password; raising it sets a new password and its secret together."
  type        = number
  default     = 1
  nullable    = false

  validation {
    condition     = var.warehouse_admin_password_version >= 1 && floor(var.warehouse_admin_password_version) == var.warehouse_admin_password_version
    error_message = "warehouse_admin_password_version is a whole number of at least 1."
  }
}

variable "blob_writer_role_id" {
  description = "Resource ID of the Vecten Blob Data Writer role bootstrap defines in the subscription: blob data actions only, so a host cannot delete or reconfigure the container its prefix sits in."
  type        = string

  validation {
    condition     = can(regex("^/subscriptions/[0-9a-fA-F-]{36}/providers/Microsoft.Authorization/roleDefinitions/[0-9a-fA-F-]{36}$", var.blob_writer_role_id))
    error_message = "blob_writer_role_id is a role definition resource ID, /subscriptions/<id>/providers/Microsoft.Authorization/roleDefinitions/<id>, as bootstrap records it."
  }
}
