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

run "network_and_bucket_carry_the_tags" {
  command = plan

  assert {
    condition = alltrue([
      for tags in [
        azurerm_virtual_network.this.tags,
        azurerm_network_security_group.hosts.tags,
        azurerm_storage_account.env.tags,
      ] : tags == tomap({ "vecten:project" = "acme", "vecten:env" = "prod" })
    ])
    error_message = "the network, its security group and the storage account carry vecten:project and vecten:env"
  }
}

run "nsg_admits_80_and_443_only" {
  command = plan

  assert {
    condition     = length(azurerm_network_security_group.hosts.security_rule) == 1
    error_message = "the hosts' security group has one rule of its own"
  }
  assert {
    condition = alltrue([
      for r in azurerm_network_security_group.hosts.security_rule :
      r.direction == "Inbound" && r.access == "Allow" && r.protocol == "Tcp" && toset(r.destination_port_ranges) == toset(["80", "443"])
    ])
    error_message = "the one rule admits TCP 80 and 443"
  }
}

run "bucket_url_names_account_and_container" {
  command = plan

  assert {
    condition     = output.bucket == "az://stexample0001/env"
    error_message = "the bucket output is az://<account>/env"
  }
  assert {
    condition     = output.secret_prefix == "kvexample0001"
    error_message = "the secret prefix is the vault prefix"
  }
}

run "shared_keys_are_off" {
  command = plan

  assert {
    condition     = azurerm_storage_account.env.shared_access_key_enabled == false && azurerm_storage_account.env.default_to_oauth_authentication
    error_message = "the storage account takes Entra ID tokens only"
  }
  assert {
    condition     = azurerm_storage_account.env.allow_nested_items_to_be_public == false && azurerm_storage_container.env.container_access_type == "private"
    error_message = "nothing in the account is public"
  }
  assert {
    condition     = azurerm_storage_account.env.min_tls_version == "TLS1_2"
    error_message = "TLS 1.2 at least"
  }
}

run "vault_prefix_too_long_for_a_vault_name" {
  command = plan

  variables {
    vault_prefix = "kvexample0001abc"
  }

  expect_failures = [var.vault_prefix]
}

run "storage_account_name_with_upper_case" {
  command = plan

  variables {
    storage_account_name = "StExample0001"
  }

  expect_failures = [var.storage_account_name]
}

run "arm_vm_size_refused" {
  command = plan

  variables {
    instance_type_overrides = { platform = "Standard_D2ps_v6" }
  }

  expect_failures = [var.instance_type_overrides]
}
