mock_provider "azurerm" {
  override_resource {
    target          = azurerm_subnet.endpoints
    override_during = plan
    values = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/vecten-acme-prod/providers/Microsoft.Network/virtualNetworks/vecten-acme-prod/subnets/endpoints"
    }
  }
  override_data {
    target = data.azurerm_key_vault.scope
    values = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/vecten-acme-prod/providers/Microsoft.KeyVault/vaults/kvexample0001-x"
    }
  }
}

variables {
  environment             = "prod"
  project_name            = "acme"
  domain                  = "data.acme.com"
  dns_zone                = "acme.com"
  region                  = "germanywestcentral"
  github_repository       = "acme/data"
  components              = ["platform", "mcp"]
  profile                 = "standard"
  size                    = "small"
  warehouse               = "postgres"
  resource_group_name     = "vecten-acme-prod"
  vault_prefix            = "kvexample0001"
  storage_account_name    = "stexample0001"
  dns_zone_resource_group = "dns"
  blob_writer_role_id     = "/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.Authorization/roleDefinitions/11111111-1111-1111-1111-111111111111"
}

run "standard_postgres_has_state_and_warehouse" {
  command = plan

  assert {
    condition     = toset(keys(module.postgres)) == toset(["state", "warehouse"])
    error_message = "standard with a Postgres warehouse has a state and a warehouse instance"
  }
  assert {
    condition     = module.postgres["state"].sku_name == "B_Standard_B2s" && module.postgres["warehouse"].sku_name == "B_Standard_B2s"
    error_message = "the small tier's warehouse and the state instance are B2s"
  }
  assert {
    condition = alltrue([
      for m in values(module.postgres) :
      m.version == "17" && m.backup_retention_days == 7 && m.auto_grow_enabled
    ])
    error_message = "every instance runs Postgres 17 with seven days of backups and storage auto-grow"
  }
  assert {
    condition     = module.postgres["warehouse"].storage_mb == 65536 && module.postgres["state"].storage_mb == 32768
    error_message = "storage follows sizing.json"
  }
  assert {
    condition     = module.postgres["warehouse"].name == "vecten-acme-prod-warehouse-le0001"
    error_message = "a server's name ends in a piece of the storage account name, since server names are global"
  }
  assert {
    condition     = alltrue([for m in values(module.postgres) : m.tags == tomap({ "vecten:project" = "acme", "vecten:env" = "prod" })])
    error_message = "every server carries the environment's tags"
  }
}

run "a_long_project_name_still_fits_the_server_name_limit" {
  command = plan

  variables {
    project_name = "a-very-long-project-name-for-the-data-team"
    environment  = "staging-eu"
  }

  assert {
    condition     = alltrue([for m in values(module.postgres) : length(m.name) <= 63 && !strcontains(m.name, "--")])
    error_message = "a Flexible Server name is at most 63 characters"
  }
  assert {
    condition     = endswith(module.postgres["warehouse"].name, "-warehouse-le0001")
    error_message = "the instance key and the suffix survive the truncation"
  }
}

run "medium_warehouse_is_general_purpose" {
  command = plan

  variables {
    size = "medium"
  }

  assert {
    condition     = module.postgres["warehouse"].sku_name == "GP_Standard_D2ds_v5" && module.postgres["state"].sku_name == "B_Standard_B2s"
    error_message = "the warehouse follows the tier and the state instance stays on its class"
  }
}

run "public_access_is_off_without_cidrs" {
  command = plan

  assert {
    condition     = alltrue([for m in values(module.postgres) : m.public_network_access_enabled == false && length(m.firewall_rules) == 0])
    error_message = "without database_public_cidrs no instance opens its public endpoint"
  }
}

run "cidrs_open_public_access_with_a_rule_each" {
  command = plan

  variables {
    database_public_cidrs = ["203.0.113.0/24", "198.51.100.7/32"]
  }

  assert {
    condition     = alltrue([for m in values(module.postgres) : m.public_network_access_enabled])
    error_message = "the opt-in opens every instance's public endpoint"
  }
  assert {
    condition = (
      toset(keys(module.postgres["warehouse"].firewall_rules)) == toset(["203.0.113.0/24", "198.51.100.7/32"])
      && module.postgres["warehouse"].firewall_rules["203.0.113.0/24"].start == "203.0.113.0"
      && module.postgres["warehouse"].firewall_rules["203.0.113.0/24"].end == "203.0.113.255"
      && module.postgres["warehouse"].firewall_rules["198.51.100.7/32"].start == "198.51.100.7"
      && module.postgres["warehouse"].firewall_rules["198.51.100.7/32"].end == "198.51.100.7"
    )
    error_message = "each listed range is one firewall rule from its first to its last address"
  }
}

run "warehouse_instance_sets_log_line_prefix" {
  command = plan

  assert {
    condition     = module.postgres["warehouse"].log_line_prefix == "%m:%r:%u@%d:[%p]:%l:%e:%s:%v:%x:%c:%q%a:"
    error_message = "the warehouse instance logs the session user and the application name"
  }
  assert {
    condition     = module.postgres["state"].log_line_prefix == null
    error_message = "under standard the state instance keeps the engine's prefix"
  }
}

run "minimal_holds_everything_on_one_instance" {
  command = plan

  variables {
    profile = "minimal"
  }

  assert {
    condition     = keys(module.postgres) == ["state"]
    error_message = "minimal has one instance"
  }
  assert {
    condition     = module.postgres["state"].log_line_prefix != null && module.postgres["state"].sku_name == "B_Standard_B2s"
    error_message = "the one instance holds the warehouse, so it logs the person and takes the minimal class"
  }
}

run "snowflake_has_no_warehouse_instance" {
  command = plan

  variables {
    warehouse = "snowflake"
  }

  assert {
    condition     = keys(module.postgres) == ["state"]
    error_message = "a Snowflake project has the state instance only"
  }
}

run "admin_secret_is_write_only" {
  command = plan

  variables {
    warehouse_admin_password_version = 3
  }

  assert {
    condition     = azurerm_key_vault_secret.admin["warehouse"].name == "SETUP-WAREHOUSE-ADMIN-PASSWORD" && azurerm_key_vault_secret.admin["warehouse"].value_wo_version == 3
    error_message = "the warehouse's admin secret is written once per password version"
  }
  assert {
    condition     = module.postgres["warehouse"].admin_password_version == 3 && module.postgres["state"].admin_password_version == 1
    error_message = "the server takes the same version as its secret"
  }
  assert {
    condition     = azurerm_key_vault_secret.admin["state"].key_vault_id == data.azurerm_key_vault.scope["setup"].id
    error_message = "the admin secrets sit in the setup vault"
  }
}

run "private_endpoint_in_the_endpoints_subnet" {
  command = plan

  assert {
    condition     = module.postgres["warehouse"].endpoint_subnet_id == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/vecten-acme-prod/providers/Microsoft.Network/virtualNetworks/vecten-acme-prod/subnets/endpoints"
    error_message = "each server's private endpoint is in the endpoints subnet"
  }
  assert {
    condition     = azurerm_private_dns_zone.postgres.name == "privatelink.postgres.database.azure.com"
    error_message = "the endpoints resolve through Azure's Postgres private zone"
  }
}

run "a_larger_tier_grows_an_existing_server" {
  command = plan

  variables {
    size                        = "medium"
    postgres_current_storage_gb = { state = 32, warehouse = 64 }
  }

  assert {
    condition     = module.postgres["warehouse"].storage_mb == 262144 && module.postgres["state"].storage_mb == 32768
    error_message = "an existing small server grows to the medium tier's 256 GB"
  }
}

run "a_server_auto_grow_raised_keeps_its_size" {
  command = plan

  variables {
    postgres_current_storage_gb = { state = 64, warehouse = 128 }
  }

  assert {
    condition     = module.postgres["warehouse"].storage_mb == 131072 && module.postgres["state"].storage_mb == 65536
    error_message = "a server past its tier's size is asked for what it holds, never less"
  }
}

run "rejects_an_open_cidr" {
  command = plan

  variables {
    database_public_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.database_public_cidrs]
}

run "rejects_the_internet_with_a_padded_prefix" {
  command = plan

  variables {
    database_public_cidrs = ["0.0.0.0/00"]
  }

  expect_failures = [var.database_public_cidrs]
}

run "rejects_an_ipv6_range" {
  command = plan

  variables {
    database_public_cidrs = ["2001:db8::/32"]
  }

  expect_failures = [var.database_public_cidrs]
}

run "rejects_an_address_without_a_prefix" {
  command = plan

  variables {
    database_public_cidrs = ["203.0.113.7"]
  }

  expect_failures = [var.database_public_cidrs]
}
