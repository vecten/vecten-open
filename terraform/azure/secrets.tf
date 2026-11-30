# Bootstrap creates the vaults, one per scope, because they outlive destroy as the other clouds'
# secrets stores do; the module only looks up the ones its hosts and secrets use.
data "azurerm_key_vault" "scope" {
  for_each = toset(["platform", "mcp", "setup"])

  name                = "${var.vault_prefix}-${each.key}"
  resource_group_name = var.resource_group_name
}

# Ephemeral, so the value lives only in Terraform's memory during one apply: the server and its
# secret take it through write-only arguments, and neither state nor plan holds it. The 8 to
# 128 characters with three classes present are what Flexible Server demands.
ephemeral "random_password" "admin" {
  for_each = local.instances

  length           = 32
  min_upper        = 1
  min_lower        = 1
  min_numeric      = 1
  min_special      = 1
  override_special = "!#%*-_=+."
}

# The JSON matches the RDS master secret, so the setup agent and add-admin read one format.
resource "azurerm_key_vault_secret" "admin" {
  for_each = local.instances

  name             = "SETUP-${upper(each.key)}-ADMIN-PASSWORD"
  key_vault_id     = data.azurerm_key_vault.scope["setup"].id
  content_type     = "application/json"
  value_wo_version = each.value.password_version
  value_wo = jsonencode({
    "username" = module.postgres[each.key].user_name
    "password" = ephemeral.random_password.admin[each.key].result
  })
  tags = local.tags

  lifecycle {
    replace_triggered_by = [terraform_data.admin_instance[each.key]]
  }
}

# A replaced server is created with this apply's password, which is new because the ephemeral
# value is drawn again on every apply, while the version number stays put; the changed ID
# replaces the secret in the same apply, so both hold the same password.
resource "terraform_data" "admin_instance" {
  for_each = local.instances

  triggers_replace = module.postgres[each.key].id
}
