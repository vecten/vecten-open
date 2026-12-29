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

run "each_binding_names_only_its_hosts_prefix" {
  command = plan

  assert {
    condition     = (toset(keys(google_storage_bucket_iam_member.host)) == toset(["platform/bundles", "platform/ship-status", "platform/prefix/platform", "mcp/bundles", "mcp/ship-status", "mcp/prefix/mcp", "mcp/dbt-records"]))
    error_message = "a host reads its bundles, writes its ship status and uses its own prefix; the MCP host also reads the dbt records"
  }

  assert {
    condition     = (google_storage_bucket_iam_member.host["platform/bundles"].condition[0].expression == "resource.name.startsWith('projects/_/buckets/${local.artifacts_bucket}/objects/bundles/platform/')" && google_storage_bucket_iam_member.host["platform/bundles"].role == "roles/storage.objectViewer")
    error_message = "a host account reads its own bundles only"
  }

  assert {
    condition     = (google_storage_bucket_iam_member.host["mcp/bundles"].condition[0].expression == "resource.name.startsWith('projects/_/buckets/${local.artifacts_bucket}/objects/bundles/mcp/')" && google_storage_bucket_iam_member.host["mcp/bundles"].role == "roles/storage.objectViewer")
    error_message = "the MCP's host account reads its own bundles only"
  }

  assert {
    condition     = (alltrue([for h in ["platform", "mcp"] : google_storage_bucket_iam_member.host["${h}/ship-status"].condition[0].expression == "resource.name.startsWith('projects/_/buckets/${local.artifacts_bucket}/objects/ship-status/${h}/')" && google_storage_bucket_iam_member.host["${h}/ship-status"].role == "roles/storage.objectUser"]))
    error_message = "a host account writes its own ship status only"
  }

  assert {
    condition     = (google_storage_bucket_iam_member.host["platform/prefix/platform"].condition[0].expression == "resource.name.startsWith('projects/_/buckets/${local.artifacts_bucket}/objects/platform/') || api.getAttribute('storage.googleapis.com/objectListPrefix', '').startsWith('platform/')")
    error_message = "the platform reads, writes and lists under platform/ only"
  }

  assert {
    condition     = (google_storage_bucket_iam_member.host["mcp/prefix/mcp"].condition[0].expression == "resource.name.startsWith('projects/_/buckets/${local.artifacts_bucket}/objects/mcp/') || api.getAttribute('storage.googleapis.com/objectListPrefix', '').startsWith('mcp/')")
    error_message = "the MCP reads, writes and lists under mcp/ only"
  }

  assert {
    condition = (google_storage_bucket_iam_member.host["mcp/dbt-records"].role == "roles/storage.objectViewer" && google_storage_bucket_iam_member.host["mcp/dbt-records"].condition[0].expression == join(" || ", [
      for r in ["built_commit", "build_finished_at", "built_relations.json"] : "resource.name == 'projects/_/buckets/${local.artifacts_bucket}/objects/platform/dbt/${r}'"
    ]))
    error_message = "the MCP reads the three build records by name"
  }
}

run "host_and_runtime_accounts_are_kept_apart" {
  command = plan

  assert {
    condition     = (alltrue([for k, b in google_storage_bucket_iam_member.host : b.member == (endswith(k, "/bundles") || endswith(k, "/ship-status") ? "serviceAccount:vecten-host-${split("/", k)[0]}@example-project.iam.gserviceaccount.com" : "serviceAccount:vecten-run-${split("/", k)[0]}@example-project.iam.gserviceaccount.com")]))
    error_message = "bundles and ship status go to the host account, everything else in the bucket to the runtime account"
  }

  assert {
    condition     = (module.host["platform"].settings.service_accounts == ["vecten-host-platform@example-project.iam.gserviceaccount.com"] && module.host["mcp"].settings.service_accounts == ["vecten-host-mcp@example-project.iam.gserviceaccount.com"])
    error_message = "the VM runs as its host account"
  }
}

run "hosts_write_only_the_secrets_they_make" {
  command = plan

  assert {
    condition = (toset(keys(google_secret_manager_secret_iam_member.writer)) == toset([
      "mcp/host/platform/AIRFLOW_DB_PASSWORD", "mcp/host/platform/LOADER_PASSWORD",
      "mcp/host/mcp/MCP_STATE_DB_PASSWORD", "mcp/host/mcp/MCP_GATE_DB_PASSWORD",
      "mcp/host/mcp/MCP_PROVISIONER_PASSWORD", "mcp/host/mcp/MCP_IMPERSONATOR_PASSWORD",
      "mcp/runtime/mcp/MCP_SIGNING_KEY", "mcp/runtime/mcp/MCP_IMPERSONATOR_PASSWORD",
      "platform/host/platform/AIRFLOW_FERNET_KEY", "platform/host/platform/AIRFLOW_API_SECRET_KEY",
      "platform/host/platform/AIRFLOW_JWT_SECRET", "platform/host/platform/AIRFLOW_ADMIN_PASSWORD",
      "platform/host/platform/AIRFLOW_BASIC_AUTH_PASSWORD",
    ]))
    error_message = "the agent writes the generated credentials and Airflow's keys, the MCP server the two it rotates"
  }

  assert {
    condition     = (alltrue([for m in values(google_secret_manager_secret_iam_member.writer) : m.role == "roles/secretmanager.secretVersionAdder"]) && alltrue([for m in values(google_secret_manager_secret_iam_member.reader) : m.role == "roles/secretmanager.secretAccessor"]) && keys(google_secret_manager_secret_iam_member.reader) == keys(google_secret_manager_secret_iam_member.writer))
    error_message = "a writer adds versions and reads them back, and can neither delete a secret nor share it"
  }

  assert {
    condition     = (!anytrue([for m in values(google_secret_manager_secret_iam_member.reader) : strcontains(m.secret_id, "-setup-")]))
    error_message = "no single-secret binding reaches the setup scope"
  }
}

run "containers_write_only_what_the_mcp_rotates" {
  command = plan

  assert {
    condition = alltrue([
      for k, m in google_secret_manager_secret_iam_member.writer :
      m.member == "serviceAccount:vecten-${split("/", k)[1] == "host" ? "host" : "run"}-${split("/", k)[0]}@example-project.iam.gserviceaccount.com"
    ])
    error_message = "a key marked host is bound to the host account, one marked runtime to the runtime account"
  }
  assert {
    condition = toset([
      for m in values(google_secret_manager_secret_iam_member.writer) : m.secret_id if strcontains(m.member, ":vecten-run-")
    ]) == toset(["vecten-acme-prod-mcp-MCP_SIGNING_KEY", "vecten-acme-prod-mcp-MCP_IMPERSONATOR_PASSWORD"])
    error_message = "DAG code runs as the platform's runtime account and must not rewrite Airflow's keys"
  }
}

run "minimal_binds_both_prefixes_to_the_one_host" {
  command = plan

  variables {
    profile = "minimal"
    host_accounts = {
      main = {
        host    = "vecten-host-main@example-project.iam.gserviceaccount.com"
        runtime = "vecten-run-main@example-project.iam.gserviceaccount.com"
      }
    }
  }

  assert {
    condition     = (toset(keys(google_storage_bucket_iam_member.host)) == toset(["main/bundles", "main/ship-status", "main/prefix/platform", "main/prefix/mcp", "main/dbt-records"]))
    error_message = "the one VM holds both components' prefixes"
  }
}

run "a_host_without_accounts_is_refused" {
  command = plan

  variables {
    host_accounts = {
      platform = {
        host    = "vecten-host-platform@example-project.iam.gserviceaccount.com"
        runtime = "vecten-run-platform@example-project.iam.gserviceaccount.com"
      }
    }
  }

  expect_failures = [var.host_accounts]
}

run "an_account_of_another_project_is_refused" {
  command = plan

  variables {
    components = ["mcp"]
    host_accounts = {
      mcp = {
        host    = "vecten-host-mcp@other-project.iam.gserviceaccount.com"
        runtime = "vecten-run-mcp@example-project.iam.gserviceaccount.com"
      }
    }
  }

  expect_failures = [var.host_accounts]
}

run "one_account_for_both_uses_is_refused" {
  command = plan

  variables {
    components = ["mcp"]
    host_accounts = {
      mcp = {
        host    = "vecten-host-mcp@example-project.iam.gserviceaccount.com"
        runtime = "vecten-host-mcp@example-project.iam.gserviceaccount.com"
      }
    }
  }

  expect_failures = [var.host_accounts]
}
