output "environment" {
  description = "Environment name."
  value       = var.environment
}

output "region" {
  description = "Azure region of the environment."
  value       = var.region
}

output "setup_host" {
  description = "Host key of the one VM that reads the admin secrets and runs the setup SQL."
  value       = local.setup_host
}

output "bucket" {
  description = "The environment's container as az://<account>/<container>: bundles, per-component prefixes, Airflow logs and dbt artifacts."
  value       = "az://${azurerm_storage_account.env.name}/${azurerm_storage_container.env.name}"
}

output "secret_prefix" {
  description = "Prefix of the environment's Key Vaults; a secret of scope s is in the vault <prefix>-<s>."
  value       = local.secret_prefix
}
