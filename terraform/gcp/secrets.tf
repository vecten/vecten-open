locals {
  # The names the VMs write. Each gets an empty secret here, because a host may only add a
  # version to a secret that exists; the same rule as the other clouds' modules decides which.
  generated_secrets = concat(
    local.has_platform ? ["platform/AIRFLOW_DB_PASSWORD"] : [],
    local.managed_warehouse ? ["platform/LOADER_PASSWORD"] : [],
    local.has_mcp ? ["mcp/MCP_STATE_DB_PASSWORD", "mcp/MCP_GATE_DB_PASSWORD"] : [],
    local.has_mcp && local.managed_warehouse ? ["mcp/MCP_PROVISIONER_PASSWORD", "mcp/MCP_IMPERSONATOR_PASSWORD"] : [],
  )
  airflow_app_secrets = local.has_platform ? [
    "platform/AIRFLOW_FERNET_KEY",
    "platform/AIRFLOW_API_SECRET_KEY",
    "platform/AIRFLOW_JWT_SECRET",
    "platform/AIRFLOW_ADMIN_PASSWORD",
    "platform/AIRFLOW_BASIC_AUTH_PASSWORD",
  ] : []
  rotated_secrets = local.has_mcp ? ["mcp/MCP_SIGNING_KEY", "mcp/MCP_IMPERSONATOR_PASSWORD"] : []
  shell_secrets   = toset(concat(local.generated_secrets, local.airflow_app_secrets, local.rotated_secrets))
}

# Kept in the environment's region: automatic replication would let Google store a value
# anywhere.
resource "google_secret_manager_secret" "shell" {
  for_each = local.shell_secrets

  project   = var.gcp_project
  secret_id = "${local.secret_prefix}-${replace(each.key, "/", "-")}"
  labels    = local.labels

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

resource "google_secret_manager_secret" "admin" {
  for_each = local.instances

  project   = var.gcp_project
  secret_id = "${local.secret_prefix}-setup-SETUP_${upper(each.key)}_ADMIN_PASSWORD"
  labels    = local.labels

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

# Ephemeral, so the value lives only in Terraform's memory during one apply: the instance and
# its secret version take it through write-only arguments, and neither state nor plan holds it.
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
resource "google_secret_manager_secret_version" "admin" {
  for_each = local.instances

  secret                 = google_secret_manager_secret.admin[each.key].id
  secret_data_wo_version = tostring(each.value.password_version)
  secret_data_wo = jsonencode({
    "username" = module.postgres[each.key].user_name
    "password" = ephemeral.random_password.admin[each.key].result
  })

  # A superseded version stays until its secret goes, so a reader of the latest version always
  # finds one. create_before_destroy would do the same here, but Terraform extends it to the
  # instance, whose name its successor cannot take while it exists.
  deletion_policy = "ABANDON"

  lifecycle {
    replace_triggered_by = [terraform_data.admin_instance[each.key]]
  }
}

# A replaced instance is created with this apply's password, which is new because the
# ephemeral value is drawn again on every apply, while the version number stays put; the
# ID, unknown until the new instance exists, replaces the secret version in the same apply, so
# both hold the same password.
resource "terraform_data" "admin_instance" {
  for_each = local.instances

  triggers_replace = module.postgres[each.key].id
}
