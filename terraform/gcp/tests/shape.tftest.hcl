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

run "only_80_and_443_come_in" {
  command = plan

  assert {
    condition     = (google_compute_firewall.web.direction == "INGRESS" && length(google_compute_firewall.web.allow) == 1)
    error_message = "one rule admits traffic"
  }

  assert {
    condition     = (alltrue([for a in google_compute_firewall.web.allow : a.protocol == "tcp" && toset(a.ports) == toset(["80", "443"])]))
    error_message = "it admits TCP 80 and 443, never 22"
  }

  assert {
    condition     = (google_compute_network.this.auto_create_subnetworks == false)
    error_message = "the network has the one subnetwork"
  }
}

run "the_bucket_is_private_and_versioned" {
  command = plan

  assert {
    condition     = (google_storage_bucket.artifacts.uniform_bucket_level_access && google_storage_bucket.artifacts.public_access_prevention == "enforced")
    error_message = "bindings alone decide who reaches the bucket, and none can be public"
  }

  assert {
    condition     = (google_storage_bucket.artifacts.versioning[0].enabled && google_storage_bucket.artifacts.force_destroy == false)
    error_message = "objects keep their versions, and only vecten destroy empties the bucket"
  }

  assert {
    condition     = (output.bucket == "gs://vecten-acme-prod-artifacts-${substr(sha256("example-project"), 0, 8)}" && output.secret_prefix == "vecten-acme-prod")
    error_message = "the bucket is named after the environment and its project"
  }

  assert {
    condition     = (google_storage_bucket.artifacts.labels == tomap({ vecten_project = "acme", vecten_env = "prod" }))
    error_message = "the bucket carries the labels"
  }
}

run "destroying_empties_the_bucket" {
  command = plan

  variables {
    destroying = true
  }

  assert {
    condition     = (google_storage_bucket.artifacts.force_destroy)
    error_message = "vecten destroy may delete a bucket that holds objects"
  }
}

run "a_long_project_name_still_fits_every_limit" {
  command = plan

  variables {
    project_name = "a-very-long-project-name-for-the-data-team-of-acme"
    environment  = "staging-eu"
  }

  assert {
    condition     = (length(google_storage_bucket.artifacts.name) <= 63 && !strcontains(google_storage_bucket.artifacts.name, "--"))
    error_message = "a bucket name is at most 63 characters"
  }

  assert {
    condition     = (alltrue([for m in values(module.host) : length(m.name) <= 63]))
    error_message = "a VM name is at most 63 characters"
  }
}

run "vms_take_no_login" {
  command = plan

  assert {
    condition     = (alltrue([for m in values(module.host) : m.settings.metadata["block-project-ssh-keys"] == "TRUE" && m.settings.metadata["enable-oslogin"] == "TRUE" && m.settings.metadata["serial-port-enable"] == "FALSE"]))
    error_message = "no project-wide key and no serial console opens a login"
  }

  assert {
    condition     = (alltrue([for m in values(module.host) : m.settings.secure_boot && m.settings.network_interfaces == 1]))
    error_message = "VMs boot verified and have one interface"
  }

  assert {
    condition     = (alltrue([for h, m in module.host : m.settings.labels == tomap({ vecten_project = "acme", vecten_env = "prod", vecten_host = h }) && m.settings.disk_labels == m.settings.labels && m.settings.address_labels == m.settings.labels]))
    error_message = "each VM, its disk and its address carry the labels and the host key"
  }

  assert {
    condition     = (alltrue([for m in values(module.host) : m.settings.zone == "europe-west3-b" && m.settings.address_region == "europe-west3"]))
    error_message = "VMs sit in zone b, which every region has"
  }
}

run "the_boot_disk_outlives_the_vm_and_grows_alone" {
  command = plan

  variables {
    root_volume_size_gb = 80
  }

  assert {
    condition     = (alltrue([for m in values(module.host) : m.settings.disk_gb == 80 && m.settings.disk_type == "pd-balanced" && m.settings.keeps_disk]))
    error_message = "the disk is a resource of its own, sized by root_volume_size_gb"
  }
}

run "user_data_installs_the_agent_the_guard_and_the_watcher" {
  command = plan

  assert {
    condition     = alltrue([for m in values(module.host) : strcontains(m.settings.metadata["user-data"], base64gzip(file("${path.module}/modules/host/agent/apply.py")))])
    error_message = "user data carries the agent, so the guard and the watcher run before any bundle"
  }

  assert {
    condition = alltrue([for m in values(module.host) : alltrue([
      length(split("apply.py install-guard", m.settings.metadata["user-data"])) == 2,
      !strcontains(split("apply.py install-guard", m.settings.metadata["user-data"])[0], "docker run"),
      strcontains(split("apply.py install-guard", m.settings.metadata["user-data"])[1], "systemctl enable --now vecten-watch.timer"),
    ])])
    error_message = "the guard is installed before anything that starts a container"
  }

  assert {
    condition = alltrue([for h, m in module.host : alltrue([
      m.settings.watch_config.cloud == "gcp",
      m.settings.watch_config.host == h,
      m.settings.watch_config.components == output.hosts[h].components,
      m.settings.watch_config.bucket == output.bucket,
      m.settings.watch_config.secret_prefix == output.secret_prefix,
      m.settings.watch_config.project_id == var.gcp_project,
      m.settings.watch_config.runtime_account == var.host_accounts[h].runtime,
      strcontains(m.settings.metadata["user-data"], jsonencode(m.settings.watch_config)),
      m.settings.metadata["vecten-watch"] == jsonencode(m.settings.watch_config),
    ])])
    error_message = "the watcher knows its host, bucket, secrets and runtime account from user data, and later changes from vecten-watch"
  }
}

run "a_volume_below_30_is_refused" {
  command = plan

  variables {
    root_volume_size_gb = 20
  }

  expect_failures = [var.root_volume_size_gb]
}

run "an_arm_machine_type_is_refused" {
  command = plan

  variables {
    instance_type_overrides = { platform = "t2a-standard-2" }
  }

  expect_failures = [var.instance_type_overrides]
}

run "a_zone_is_no_region" {
  command = plan

  variables {
    region = "europe-west3-a"
  }

  expect_failures = [var.region]
}
