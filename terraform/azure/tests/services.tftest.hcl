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


run "standard_has_a_host_per_component" {
  command = plan

  assert {
    condition     = toset(keys(module.host)) == toset(["platform", "mcp"])
    error_message = "standard runs one VM per component"
  }
  assert {
    condition     = output.setup_host == "mcp"
    error_message = "the MCP VM is the setup host when mcp is a component"
  }
}

run "minimal_has_one_host" {
  command = plan

  variables {
    profile = "minimal"
  }

  assert {
    condition     = keys(module.host) == ["main"] && module.host["main"].vm_size == "Standard_D2as_v6"
    error_message = "minimal runs one VM of at least 8 GB"
  }
  assert {
    condition     = output.setup_host == "main"
    error_message = "the one VM is the setup host"
  }
}

run "mcp_only_has_the_mcp_host" {
  command = plan

  variables {
    components = ["mcp"]
  }

  assert {
    condition     = keys(module.host) == ["mcp"] && keys(module.postgres) == ["state"]
    error_message = "an MCP-only project has the MCP VM and the state instance"
  }
}

run "records_point_at_each_hosts_ip" {
  command = plan

  variables {
    service_hostnames = { app = "mcp" }
  }

  assert {
    condition     = toset(keys(azurerm_dns_a_record.hostname)) == toset(["airflow.data.acme.com", "mcp.data.acme.com", "app.data.acme.com"])
    error_message = "one record per built-in and service hostname"
  }
  assert {
    condition = (
      azurerm_dns_a_record.hostname["airflow.data.acme.com"].name == "airflow.data"
      && azurerm_dns_a_record.hostname["app.data.acme.com"].name == "app.data"
      && alltrue([for r in values(azurerm_dns_a_record.hostname) : r.ttl == 60 && r.zone_name == "acme.com" && r.resource_group_name == "dns"])
    )
    error_message = "records sit in the zone's own resource group, named relative to the zone, with a 60 s TTL"
  }
}

run "hostnames_directly_under_the_zone_are_named_by_label" {
  command = plan

  variables {
    domain   = "acme.com"
    dns_zone = "acme.com"
  }

  assert {
    condition     = azurerm_dns_a_record.hostname["airflow.acme.com"].name == "airflow"
    error_message = "a hostname directly under the zone is named by its label"
  }
}

run "vms_carry_their_host_tag_and_own_identity" {
  command = plan

  assert {
    condition = alltrue([
      for h, m in module.host :
      m.tags == tomap({ "vecten:project" = "acme", "vecten:env" = "prod", "vecten:host" = h })
    ])
    error_message = "each VM carries the environment's tags and its host key"
  }
}
