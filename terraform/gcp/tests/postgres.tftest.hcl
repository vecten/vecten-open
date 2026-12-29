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

run "standard_has_state_and_warehouse" {
  command = plan

  assert {
    condition     = (toset(keys(module.postgres)) == toset(["state", "warehouse"]))
    error_message = "standard with a Postgres warehouse has a state and a warehouse instance"
  }

  assert {
    condition     = (module.postgres["state"].settings.tier == "db-custom-1-3840" && module.postgres["warehouse"].settings.tier == "db-custom-1-3840")
    error_message = "the small tier runs both instances on db-custom-1-3840"
  }

  assert {
    condition     = (alltrue([for m in values(module.postgres) : m.settings.version == "POSTGRES_17" && m.settings.edition == "ENTERPRISE"]))
    error_message = "every instance runs Postgres 17 on the Enterprise edition, since Enterprise Plus refuses these tiers"
  }

  assert {
    condition     = (alltrue([for m in values(module.postgres) : m.settings.backup == { enabled = true, point_in_time_recovery = true, log_days = 7, retained = 7 } && m.settings.retain_backups_on_delete]))
    error_message = "seven days of backups with point-in-time recovery, and backups outlive the instance"
  }

  assert {
    condition     = (module.postgres["warehouse"].settings.storage_gb == 50 && module.postgres["state"].settings.storage_gb == 20 && alltrue([for m in values(module.postgres) : m.settings.autoresize]))
    error_message = "storage follows sizing.json and grows by itself"
  }

  assert {
    condition     = (module.postgres["warehouse"].name == "vecten-acme-prod-warehouse" && alltrue([for m in values(module.postgres) : m.settings.labels == tomap({ vecten_project = "acme", vecten_env = "prod" })]))
    error_message = "each instance is named after the environment and carries its labels"
  }
}

run "prod_is_protected_from_deletion" {
  command = plan

  assert {
    condition     = (alltrue([for m in values(module.postgres) : m.settings.deletion_protection]))
    error_message = "Google refuses to delete a prod instance"
  }
}

run "destroying_lifts_the_protection" {
  command = plan

  variables {
    destroying = true
  }

  assert {
    condition     = (!anytrue([for m in values(module.postgres) : m.settings.deletion_protection]))
    error_message = "vecten destroy lifts the protection"
  }
}

run "another_environment_is_not_protected" {
  command = plan

  variables {
    environment = "staging"
  }

  assert {
    condition     = (!anytrue([for m in values(module.postgres) : m.settings.deletion_protection]))
    error_message = "only prod is protected, as on AWS"
  }
}

run "no_public_address_without_cidrs" {
  command = plan

  assert {
    condition     = (alltrue([for m in values(module.postgres) : !m.settings.public && length(m.settings.admitted) == 0]))
    error_message = "without database_public_cidrs no instance has a public address"
  }

  assert {
    condition     = (alltrue([for m in values(module.postgres) : m.settings.ssl_mode == "ENCRYPTED_ONLY" && m.settings.server_ca_mode == "GOOGLE_MANAGED_CAS_CA"]))
    error_message = "every connection is encrypted and the certificate comes from the shared authority"
  }
}

run "cidrs_open_a_public_address_to_those_ranges" {
  command = plan

  variables {
    database_public_cidrs = ["203.0.113.0/24", "198.51.100.7/32"]
  }

  assert {
    condition     = (alltrue([for m in values(module.postgres) : m.settings.public && toset(m.settings.admitted) == toset(["203.0.113.0/24", "198.51.100.7/32"])]))
    error_message = "the opt-in admits exactly the listed ranges"
  }
}

run "the_whole_internet_is_refused" {
  command = plan

  variables {
    database_public_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.database_public_cidrs]
}

run "flags_carry_the_budget_and_the_person" {
  command = plan

  assert {
    condition     = (module.postgres["warehouse"].settings.flags == tomap({ max_connections = "180", log_line_prefix = "%m:%r:%u@%d:[%p]:%l:%e:%s:%v:%x:%c:%q%a:" }))
    error_message = "the warehouse instance admits its budget and logs the session user and the application name"
  }

  assert {
    condition     = (module.postgres["state"].settings.flags == tomap({ max_connections = "180" }))
    error_message = "under standard the state instance keeps the engine's prefix"
  }
}

run "minimal_holds_everything_on_one_instance" {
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
    condition     = (keys(module.postgres) == ["state"] && contains(keys(module.postgres["state"].settings.flags), "log_line_prefix"))
    error_message = "minimal has one instance, which holds the warehouse and logs the person"
  }
}

run "snowflake_has_no_warehouse_instance" {
  command = plan

  variables {
    warehouse = "snowflake"
  }

  assert {
    condition     = (keys(module.postgres) == ["state"])
    error_message = "a Snowflake project has the state instance only"
  }

  assert {
    condition     = (!contains(keys(module.postgres["state"].settings.flags), "log_line_prefix"))
    error_message = "the state instance holds no warehouse"
  }
}

run "the_private_connection_is_abandoned_on_destroy" {
  command = plan

  assert {
    condition     = (google_service_networking_connection.databases.deletion_policy == "ABANDON")
    error_message = "Google refuses to delete the connection straight after the instances, and the network could not go"
  }

  assert {
    condition     = (google_compute_global_address.databases.purpose == "VPC_PEERING" && google_compute_global_address.databases.address == "10.20.16.0" && google_compute_global_address.databases.prefix_length == 20)
    error_message = "the databases' range is fixed and lies outside the hosts' subnetwork"
  }
}

run "the_whole_internet_with_a_padded_prefix_is_refused" {
  command = plan

  variables {
    database_public_cidrs = ["0.0.0.0/00"]
  }

  expect_failures = [var.database_public_cidrs]
}

run "an_ipv6_range_is_refused" {
  command = plan

  variables {
    database_public_cidrs = ["2001:db8::/32"]
  }

  expect_failures = [var.database_public_cidrs]
}

run "an_ipv4_mapped_range_is_refused" {
  command = plan

  variables {
    database_public_cidrs = ["::ffff:203.0.113.0/120"]
  }

  expect_failures = [var.database_public_cidrs]
}

run "an_address_without_a_prefix_is_refused" {
  command = plan

  variables {
    database_public_cidrs = ["203.0.113.7"]
  }

  expect_failures = [var.database_public_cidrs]
}
