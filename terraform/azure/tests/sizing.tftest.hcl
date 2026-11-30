mock_provider "azurerm" {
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


run "small_tier" {
  command = plan

  assert {
    condition     = module.host["platform"].vm_size == "Standard_D2als_v6" && module.host["mcp"].vm_size == "Standard_D2als_v6"
    error_message = "the small tier's VMs are D2als_v6"
  }
}

run "large_tier_leaves_the_platform_vm_small" {
  command = plan

  variables {
    size = "large"
  }

  assert {
    condition     = module.host["mcp"].vm_size == "Standard_D4as_v6" && module.host["platform"].vm_size == "Standard_D2als_v6"
    error_message = "the MCP VM follows the tier, the platform VM platform_size"
  }
  assert {
    condition     = module.postgres["warehouse"].sku_name == "GP_Standard_D4ds_v5" && module.postgres["warehouse"].storage_mb == 524288
    error_message = "the large warehouse is D4ds_v5 with 512 GB"
  }
}

run "overrides_win" {
  command = plan

  variables {
    instance_type_overrides = { platform = "Standard_D4as_v6", warehouse = "GP_Standard_D8ds_v5", state = "B_Standard_B2ms" }
  }

  assert {
    condition = (
      module.host["platform"].vm_size == "Standard_D4as_v6"
      && module.postgres["warehouse"].sku_name == "GP_Standard_D8ds_v5"
      && module.postgres["state"].sku_name == "B_Standard_B2ms"
    )
    error_message = "instance_type_overrides wins over sizing.json"
  }
}

run "minimal_medium_takes_the_minimal_class" {
  command = plan

  variables {
    profile = "minimal"
    size    = "medium"
  }

  assert {
    condition     = module.postgres["state"].sku_name == "GP_Standard_D2ds_v5" && module.postgres["state"].storage_mb == 262144
    error_message = "minimal's one instance takes the tier's minimal class and warehouse storage"
  }
}
