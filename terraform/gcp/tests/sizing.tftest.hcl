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

run "small_tier" {
  command = plan

  assert {
    condition     = (module.host["platform"].settings.machine_type == "e2-medium" && module.host["mcp"].settings.machine_type == "e2-medium")
    error_message = "the small tier's VMs are e2-medium"
  }
}

run "large_tier_leaves_the_platform_vm_small" {
  command = plan

  variables {
    size = "large"
  }

  assert {
    condition     = (module.host["mcp"].settings.machine_type == "e2-standard-4" && module.host["platform"].settings.machine_type == "e2-medium")
    error_message = "the MCP VM follows the tier, the platform VM platform_size"
  }

  assert {
    condition     = (module.postgres["warehouse"].settings.tier == "db-custom-4-16384" && module.postgres["warehouse"].settings.storage_gb == 500 && module.postgres["warehouse"].settings.flags["max_connections"] == "1600")
    error_message = "the large warehouse has four processors, 16 GB and its connection budget"
  }

  assert {
    condition     = (module.postgres["state"].settings.tier == "db-custom-1-3840")
    error_message = "the state instance stays on its tier"
  }
}

run "overrides_win" {
  command = plan

  variables {
    instance_type_overrides = { platform = "e2-standard-8", warehouse = "db-custom-8-32768", state = "db-custom-2-7680" }
  }

  assert {
    condition     = (module.host["platform"].settings.machine_type == "e2-standard-8" && module.postgres["warehouse"].settings.tier == "db-custom-8-32768" && module.postgres["state"].settings.tier == "db-custom-2-7680")
    error_message = "instance_type_overrides wins over sizing.json"
  }
}

run "minimal_takes_the_warehouse_tier_and_storage" {
  command = plan

  variables {
    profile = "minimal"
    host_accounts = {
      main = {
        host    = "vecten-host-main@example-project.iam.gserviceaccount.com"
        runtime = "vecten-run-main@example-project.iam.gserviceaccount.com"
      }
    }
    size = "medium"
  }

  assert {
    condition     = (module.postgres["state"].settings.tier == "db-custom-2-8192" && module.postgres["state"].settings.storage_gb == 200 && module.postgres["state"].settings.flags["max_connections"] == "800")
    error_message = "minimal's one instance is sized for the warehouse"
  }
}
