# Access is uniform, so no object ACL can bypass the hosts' conditioned bindings.
resource "google_storage_bucket" "artifacts" {
  name                        = local.artifacts_bucket
  project                     = var.gcp_project
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  # Only vecten destroy sets destroying, after it has backed up the databases.
  force_destroy = var.destroying
  labels        = local.labels

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      days_since_noncurrent_time = 30
      matches_prefix             = ["bundles/"]
      with_state                 = "ARCHIVED"
    }
  }

  lifecycle {
    precondition {
      condition     = length(local.artifacts_project_part) > 0 && length(local.artifacts_bucket) <= 63
      error_message = "The environment name leaves no room for the project in a 63-character bucket name; use a shorter environment name."
    }
  }
}
