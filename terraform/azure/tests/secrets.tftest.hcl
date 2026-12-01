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


run "shells_follow_the_components" {
  command = plan

  assert {
    condition = toset([for s in values(azurerm_key_vault_secret.shell) : s.name]) == toset([
      "AIRFLOW-DB-PASSWORD", "LOADER-PASSWORD", "MCP-STATE-DB-PASSWORD", "MCP-GATE-DB-PASSWORD",
      "MCP-PROVISIONER-PASSWORD", "MCP-IMPERSONATOR-PASSWORD", "MCP-SIGNING-KEY",
      "AIRFLOW-FERNET-KEY", "AIRFLOW-API-SECRET-KEY", "AIRFLOW-JWT-SECRET",
      "AIRFLOW-ADMIN-PASSWORD", "AIRFLOW-BASIC-AUTH-PASSWORD",
    ])
    error_message = "every name a VM writes has a placeholder, named with - for _"
  }
  assert {
    condition     = alltrue([for s in values(azurerm_key_vault_secret.shell) : s.content_type == "vecten/unset" && s.value_wo_version == 1])
    error_message = "a placeholder is marked as not yet generated and written once"
  }
}

run "mcp_only_shells" {
  command = plan

  variables {
    components = ["mcp"]
  }

  assert {
    condition     = toset([for s in values(azurerm_key_vault_secret.shell) : s.name]) == toset(["MCP-STATE-DB-PASSWORD", "MCP-GATE-DB-PASSWORD", "MCP-SIGNING-KEY", "MCP-IMPERSONATOR-PASSWORD"])
    error_message = "an MCP-only project over an existing warehouse has the MCP's own names only"
  }
}
