locals {
  # The module is sourced by tag and cannot read versions.toml; a test holds these equal to it.
  compose_plugin_version = "5.5.1"
  buildx_plugin_version  = "0.37.2"
  certbot_image          = "certbot/certbot:v5.8.0"
  postgres_major         = "17"

  sizing = jsondecode(file("${path.module}/sizing.json"))
  tier   = local.sizing.tiers[var.size]

  # The live-check sweep finds leftovers by these two tags, and a soft-deleted vault keeps them.
  tags = {
    "vecten:project" = var.project_name
    "vecten:env"     = var.environment
  }

  # Must stay identical to vecten.deploy.names.name_prefix.
  env_slug     = trim(replace(lower(var.environment), "/[^a-z0-9]+/", "-"), "-")
  project_slug = trim(replace(lower(var.project_name), "/[^a-z0-9]+/", "-"), "-")
  project_part = trim(substr(local.project_slug, 0, 44 - length(local.env_slug)), "-")
  name_prefix  = "vecten-${local.project_part}-${local.env_slug}"
  # Server names are global: each ends in this piece of the bootstrap-derived account name.
  server_suffix = substr(var.storage_account_name, length(var.storage_account_name) - 6, 6)

  container     = "env"
  bucket        = "az://${var.storage_account_name}/${local.container}"
  secret_prefix = var.vault_prefix

  components   = [for c in ["platform", "mcp"] : c if contains(var.components, c)]
  has_platform = contains(local.components, "platform")
  has_mcp      = contains(local.components, "mcp")

  hostname_of = {
    platform = "airflow.${var.domain}"
    mcp      = "mcp.${var.domain}"
  }

  host_components = var.profile == "minimal" ? { main = local.components } : { for c in local.components : c => [c] }
  host_of         = { for c in local.components : c => (var.profile == "minimal" ? "main" : c) }
  host_hostnames = {
    for h, cs in local.host_components : h => [for c in cs : local.hostname_of[c]]
  }
  service_hostname_of = {
    for label, c in var.service_hostnames : (label == "@" ? var.domain : "${label}.${var.domain}") => local.host_of[c]
  }
  host_service_hostnames = {
    for h in keys(local.host_components) : h => sort([for name, host in local.service_hostname_of : name if host == h])
  }
  setup_host = var.profile == "minimal" ? "main" : (local.has_mcp ? "mcp" : "platform")

  default_host_types = {
    platform = local.sizing.tiers[var.platform_size].vm
    mcp      = local.tier.vm
    main     = local.sizing.minimal_vm
  }
  host_instance_types = {
    for h in keys(local.host_components) : h => lookup(var.instance_type_overrides, h, local.default_host_types[h])
  }

  state_databases = concat(
    local.has_platform ? ["airflow"] : [],
    local.has_mcp ? ["mcp_state"] : [],
  )
  # An MCP-only project always sits over an existing warehouse, so only the platform brings one.
  managed_warehouse = local.has_platform && var.warehouse == "postgres"
  instance_databases = var.profile == "minimal" ? {
    state = concat(local.state_databases, local.managed_warehouse ? ["warehouse"] : [])
    } : merge(
    { state = local.state_databases },
    local.managed_warehouse ? { warehouse = ["warehouse"] } : {},
  )
  # The instance holding the warehouse database serves the loaders and every person's MCP
  # pool, so it takes the class the tier's connection budget was sized for.
  instances = {
    for key, dbs in local.instance_databases : key => {
      databases = dbs
      sku_name = lookup(
        var.instance_type_overrides,
        key,
        contains(dbs, "warehouse") ? (var.profile == "minimal" ? local.tier.minimal_class : local.tier.warehouse_class) : local.sizing.state_class,
      )
      storage_gb = max(
        contains(dbs, "warehouse") ? local.tier.warehouse_storage_gb : local.sizing.state_storage_gb,
        lookup(var.postgres_current_storage_gb, key, 0),
      )
      log_line_prefix  = contains(dbs, "warehouse") ? var.log_line_prefix : null
      password_version = key == "warehouse" ? var.warehouse_admin_password_version : var.state_admin_password_version
    }
  }
}
