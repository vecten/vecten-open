mock_provider "google" {}

variables {
  environment       = "prod"
  project_name      = "acme"
  domain            = "data.acme.com"
  dns_zone          = "acme.com"
  region            = "europe-west3"
  github_repository = "acme/data"
  components        = ["platform", "mcp"]
  profile           = "standard"
  size              = "small"
  warehouse         = "postgres"
  gcp_project       = "example-project"
  dns_zone_name     = "acme-com"
  host_accounts = {
    platform = {
      host    = "vecten-host-platform@example-project.iam.gserviceaccount.com"
      runtime = "vecten-run-platform@example-project.iam.gserviceaccount.com"
    }
    mcp = {
      host    = "vecten-host-mcp@example-project.iam.gserviceaccount.com"
      runtime = "vecten-run-mcp@example-project.iam.gserviceaccount.com"
    }
  }
}

run "empty_secrets_follow_the_components" {
  command = plan

  assert {
    condition = (toset([for s in values(google_secret_manager_secret.shell) : trimprefix(s.secret_id, "vecten-acme-prod-")]) == toset([
      "platform-AIRFLOW_DB_PASSWORD", "platform-LOADER_PASSWORD", "mcp-MCP_STATE_DB_PASSWORD",
      "mcp-MCP_GATE_DB_PASSWORD", "mcp-MCP_PROVISIONER_PASSWORD", "mcp-MCP_IMPERSONATOR_PASSWORD",
      "mcp-MCP_SIGNING_KEY", "platform-AIRFLOW_FERNET_KEY", "platform-AIRFLOW_API_SECRET_KEY",
      "platform-AIRFLOW_JWT_SECRET", "platform-AIRFLOW_ADMIN_PASSWORD", "platform-AIRFLOW_BASIC_AUTH_PASSWORD",
    ]))
    error_message = "every name a VM writes exists, under vecten-<project>-<env>-<scope>-<NAME>"
  }

  assert {
    condition     = (alltrue([for s in concat(values(google_secret_manager_secret.shell), values(google_secret_manager_secret.admin)) : s.replication[0].user_managed[0].replicas[0].location == "europe-west3" && s.labels == tomap({ vecten_project = "acme", vecten_env = "prod" })]))
    error_message = "secrets stay in the environment's region and carry its labels"
  }
}

run "mcp_only" {
  command = plan

  variables {
    components = ["mcp"]
  }

  assert {
    condition     = (toset([for s in values(google_secret_manager_secret.shell) : trimprefix(s.secret_id, "vecten-acme-prod-mcp-")]) == toset(["MCP_STATE_DB_PASSWORD", "MCP_GATE_DB_PASSWORD", "MCP_SIGNING_KEY", "MCP_IMPERSONATOR_PASSWORD"]))
    error_message = "an MCP-only project over an existing warehouse has the MCP's own names only"
  }
}

run "an_admin_secret_per_instance" {
  command = plan

  variables {
    warehouse_admin_password_version = 3
  }

  assert {
    condition     = (google_secret_manager_secret.admin["warehouse"].secret_id == "vecten-acme-prod-setup-SETUP_WAREHOUSE_ADMIN_PASSWORD" && output.postgres["warehouse"].master_secret == "SETUP_WAREHOUSE_ADMIN_PASSWORD")
    error_message = "the admin credentials sit in the setup scope"
  }

  assert {
    condition     = (google_secret_manager_secret_version.admin["warehouse"].secret_data_wo_version == "3" && module.postgres["warehouse"].admin_password_version == 3 && module.postgres["state"].admin_password_version == 1)
    error_message = "the instance takes the same password version as its secret"
  }

  assert {
    condition     = (alltrue([for v in values(google_secret_manager_secret_version.admin) : v.secret_data == null]))
    error_message = "no secret value is an ordinary argument"
  }
}
