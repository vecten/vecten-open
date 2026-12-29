variable "environment" {
  description = "Environment name, the tfvars file stem (prod, staging, ...)."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9]*(-[a-z0-9]+)*$", var.environment)) && length(var.environment) <= 32 && var.environment != "local"
    error_message = "environment is lowercase letters, digits and hyphens, starting with a letter, with no hyphen at the end or next to another, at most 32 characters, and not local."
  }
}

variable "project_name" {
  description = "Project name from vecten.toml; the vecten_project label carries it verbatim."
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
  description = "DNS name of the Cloud DNS zone that holds the records."
  type        = string
}

variable "region" {
  description = "Google Cloud region of every resource, such as europe-west3."
  type        = string

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "region is a Google Cloud region such as europe-west3 or europe-central2, not a zone."
  }
}

# Part of the inputs every cloud module shares; on Google Cloud bootstrap builds the
# identity provider's condition from it.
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
  description = "Snowflake ORG-ACCOUNT, read by the Snowflake root; the Google Cloud module ignores it."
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
  description = "Size in GB of every VM's boot disk, which holds the images and the named volumes."
  type        = number
  default     = 30
  nullable    = false

  # A persistent disk can grow but never shrink.
  validation {
    condition     = var.root_volume_size_gb >= 30 && floor(var.root_volume_size_gb) == var.root_volume_size_gb
    error_message = "root_volume_size_gb is a whole number of GB, at least 30."
  }
}

variable "instance_type_overrides" {
  description = "Machine types and Cloud SQL tiers that win over sizing.json, keyed by platform, mcp, main, state or warehouse."
  type        = map(string)
  default     = {}
  nullable    = false

  validation {
    condition     = alltrue([for k in keys(var.instance_type_overrides) : contains(["platform", "mcp", "main", "state", "warehouse"], k)])
    error_message = "instance_type_overrides keys must be among: platform, mcp, main, state, warehouse."
  }

  # User data installs the amd64 Compose and buildx builds; on Google Cloud these families
  # are Arm.
  validation {
    condition = alltrue([
      for k, t in var.instance_type_overrides :
      !can(regex("^(t2a|c4a|n4a|a4x)-", t)) if contains(["platform", "mcp", "main"], k)
    ])
    error_message = "instance_type_overrides names an Arm machine type (such as t2a-standard-2); vecten VMs need an x86_64 type such as e2-standard-2."
  }
}

variable "database_public_cidrs" {
  description = "Explicit opt-in: CIDRs the instances' public address admits. Empty keeps every instance without a public address."
  type        = list(string)
  default     = []
  nullable    = false

  validation {
    # cidrhost also takes IPv6, which Cloud SQL refuses here, and a prefix written as /00.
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

variable "destroying" {
  description = "Set by vecten destroy before terraform destroy, to empty the bucket and lift deletion protection."
  type        = bool
  default     = false
  nullable    = false
}

variable "gcp_project" {
  description = "ID of the Google Cloud project that holds this environment and no other."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.gcp_project))
    error_message = "gcp_project is a project ID: 6 to 30 lowercase letters, digits and hyphens, starting with a letter and not ending in a hyphen."
  }
}

variable "dns_zone_name" {
  description = "Name of the Cloud DNS managed zone that holds dns_zone, which bootstrap finds and records."
  type        = string

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$", var.dns_zone_name))
    error_message = "dns_zone_name is the managed zone's own name, such as acme-com, and not its DNS name."
  }
}

variable "dns_zone_project" {
  description = "Project of the Cloud DNS zone, where it is not gcp_project."
  type        = string
  default     = null
}

variable "host_accounts" {
  description = "Per host key, the addresses of the two service accounts bootstrap creates: host, attached to the VM and used by the agent, and runtime, which the containers act as."
  type = map(object({
    host    = string
    runtime = string
  }))

  validation {
    condition = alltrue(flatten([
      for a in values(var.host_accounts) : [
        for email in [a.host, a.runtime] : startswith(email, "vecten-") && endswith(email, "@${var.gcp_project}.iam.gserviceaccount.com")
      ]
    ]))
    error_message = "host_accounts holds service accounts of gcp_project whose names start with vecten-, as bootstrap records them."
  }
  validation {
    condition     = length(distinct(flatten([for a in values(var.host_accounts) : [a.host, a.runtime]]))) == 2 * length(var.host_accounts)
    error_message = "host_accounts names one account twice; every host has two accounts of its own."
  }
  validation {
    condition     = alltrue([for h in(var.profile == "minimal" ? ["main"] : var.components) : contains(keys(var.host_accounts), h)])
    error_message = "host_accounts has no accounts for a host the components and profile need; run vecten bootstrap for this environment."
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
