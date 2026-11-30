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


run "platform_host_roles" {
  command = plan

  assert {
    condition = toset([for k, a in azurerm_role_assignment.host : k if startswith(k, "platform/")]) == toset([
      "platform/vault/platform", "platform/blob", "platform/read",
      "platform/secret/platform/AIRFLOW_FERNET_KEY", "platform/secret/platform/AIRFLOW_API_SECRET_KEY",
      "platform/secret/platform/AIRFLOW_JWT_SECRET", "platform/secret/platform/AIRFLOW_ADMIN_PASSWORD",
      "platform/secret/platform/AIRFLOW_BASIC_AUTH_PASSWORD",
    ])
    error_message = "the platform VM reads its vault, writes its prefix, reads its bundles and writes the Airflow secrets only"
  }
  assert {
    condition = (
      strcontains(azurerm_role_assignment.host["platform/blob"].condition, "StringStartsWith 'platform/'")
      && !strcontains(azurerm_role_assignment.host["platform/blob"].condition, "'mcp/'")
    )
    error_message = "the platform VM's writes are bound to platform/"
  }
  assert {
    condition     = azurerm_role_assignment.host["platform/read"].condition == "(@Resource[Microsoft.Storage/storageAccounts/blobServices/containers/blobs:path] StringStartsWith 'bundles/platform/')"
    error_message = "the platform VM reads only its own bundles"
  }
}

run "mcp_host_roles" {
  command = plan

  assert {
    condition = toset([for k, a in azurerm_role_assignment.host : k if startswith(k, "mcp/") && !startswith(k, "mcp/secret/")]) == toset([
      "mcp/vault/mcp", "mcp/vault/setup", "mcp/blob", "mcp/read",
    ])
    error_message = "the MCP VM reads its vault and, as setup host, the setup vault; writes mcp/; reads its bundles and the dbt records"
  }
  assert {
    condition = toset([for k, a in azurerm_role_assignment.host : trimprefix(k, "mcp/secret/") if startswith(k, "mcp/secret/")]) == toset([
      "platform/AIRFLOW_DB_PASSWORD", "platform/LOADER_PASSWORD", "mcp/MCP_STATE_DB_PASSWORD",
      "mcp/MCP_GATE_DB_PASSWORD", "mcp/MCP_PROVISIONER_PASSWORD", "mcp/MCP_IMPERSONATOR_PASSWORD",
      "mcp/MCP_SIGNING_KEY",
    ])
    error_message = "the setup host writes exactly the generated credentials and the MCP's rotated names"
  }
  assert {
    condition = azurerm_role_assignment.host["mcp/read"].condition == join(" OR ", concat(
      ["(@Resource[Microsoft.Storage/storageAccounts/blobServices/containers/blobs:path] StringStartsWith 'bundles/mcp/')"],
      [
        for r in ["platform/dbt/built_commit", "platform/dbt/build_finished_at", "platform/dbt/built_relations.json"] :
        "(@Resource[Microsoft.Storage/storageAccounts/blobServices/containers/blobs:path] StringEquals '${r}')"
      ],
    ))
    error_message = "the MCP VM reads its bundles and exactly the three dbt records under platform/, in one assignment"
  }
}

run "minimal_main_holds_both" {
  command = plan

  variables {
    profile = "minimal"
  }

  assert {
    condition = toset([for k, a in azurerm_role_assignment.host : k if !strcontains(k, "/secret/")]) == toset([
      "main/vault/platform", "main/vault/mcp", "main/vault/setup", "main/blob", "main/read",
    ])
    error_message = "the one VM holds both components' roles and the setup host's"
  }
  assert {
    condition = (
      strcontains(azurerm_role_assignment.host["main/blob"].condition, "StringStartsWith 'platform/'")
      && strcontains(azurerm_role_assignment.host["main/blob"].condition, "StringStartsWith 'mcp/'")
    )
    error_message = "Azure takes one assignment per scope, role and principal, so the one VM's two prefixes share one condition"
  }
}

run "every_assignment_is_one_of_four_roles_to_a_service_principal" {
  command = plan

  assert {
    condition = alltrue([
      for k, a in azurerm_role_assignment.host :
      (
        endswith(k, "/blob")
        ? a.role_definition_id == var.blob_writer_role_id
        : contains(["Key Vault Secrets User", "Key Vault Secrets Officer", "Storage Blob Data Reader"], a.role_definition_name)
      )
      && a.principal_type == "ServicePrincipal"
      && (a.condition == null ? true : a.condition_version == "2.0")
    ])
    error_message = "hosts get only the four data roles the deploy identity may grant"
  }
  assert {
    condition = alltrue([
      for k, a in azurerm_role_assignment.host :
      a.role_definition_id == var.blob_writer_role_id if endswith(k, "/blob")
    ])
    error_message = "a host writes its prefix through the writer role, which cannot delete the container"
  }
}
