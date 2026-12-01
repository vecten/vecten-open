# Shared keys are off, so every request carries an Entra ID token and the hosts' role
# assignments, conditioned on blob paths, are the only way in. The thin root sets the
# provider's storage_use_azuread, without which Terraform itself would reach for a key.
resource "azurerm_storage_account" "env" {
  name                            = var.storage_account_name
  resource_group_name             = var.resource_group_name
  location                        = var.region
  account_kind                    = "StorageV2"
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  shared_access_key_enabled       = false
  default_to_oauth_authentication = true
  allow_nested_items_to_be_public = false
  tags                            = local.tags
}

resource "azurerm_storage_container" "env" {
  name                  = local.container
  storage_account_id    = azurerm_storage_account.env.id
  container_access_type = "private"
}
