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

run "standard_has_a_host_per_component" {
  command = plan

  assert {
    condition     = (toset(keys(module.host)) == toset(["platform", "mcp"]) && output.setup_host == "mcp")
    error_message = "standard runs one VM per component, and the MCP VM sets the databases up"
  }
}

run "minimal_has_one_host" {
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
    condition     = (keys(module.host) == ["main"] && module.host["main"].settings.machine_type == "e2-standard-2" && output.setup_host == "main")
    error_message = "minimal runs one VM of at least 8 GB"
  }
}

run "mcp_only_has_the_mcp_host" {
  command = plan

  variables {
    components = ["mcp"]
  }

  assert {
    condition     = (keys(module.host) == ["mcp"] && keys(module.postgres) == ["state"])
    error_message = "an MCP-only project has the MCP VM and the state instance"
  }
}

run "records_are_full_names_in_the_zone" {
  command = plan

  variables {
    service_hostnames = { app = "mcp" }
  }

  assert {
    condition     = (toset([for r in values(google_dns_record_set.hostname) : r.name]) == toset(["airflow.data.acme.com.", "mcp.data.acme.com.", "app.data.acme.com."]))
    error_message = "one record per built-in and service hostname, each ending in the dot Cloud DNS wants"
  }

  assert {
    condition     = (alltrue([for r in values(google_dns_record_set.hostname) : r.type == "A" && r.ttl == 60 && r.managed_zone == "acme-com" && r.project == "example-project"]))
    error_message = "records are A records in the zone of the environment's project"
  }

  assert {
    condition     = (output.hosts["mcp"].service_hostnames == tolist(["app.data.acme.com"]))
    error_message = "the outputs name the service hostnames"
  }
}

run "a_zone_in_another_project" {
  command = plan

  variables {
    dns_zone_project = "dns-project"
  }

  assert {
    condition     = (alltrue([for r in values(google_dns_record_set.hostname) : r.project == "dns-project"]))
    error_message = "records go to the project that holds the zone"
  }
}
