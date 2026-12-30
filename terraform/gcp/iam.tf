# Bootstrap makes the accounts and binds each secret scope to them by name prefix, because
# those are bindings on the project, which the deploy identity may not change. The module
# binds what it creates itself: the bucket and single secrets.
locals {
  objects = "projects/_/buckets/${local.artifacts_bucket}/objects/"

  # The records vecten_shared.osi.revision reads: the commit dbt last built, when its last
  # build finished, and the relations the last full build made.
  dbt_records = [
    "platform/dbt/built_commit",
    "platform/dbt/build_finished_at",
    "platform/dbt/built_relations.json",
  ]

  # A listing names no object, so it is bound by the prefix its request names; each prefix ends
  # in a slash, without which it would also match a folder whose name only begins the same way.
  bucket_bindings = merge([for h, cs in local.host_components : merge(
    { "${h}/bundles" = {
      member     = var.host_accounts[h].host
      role       = "roles/storage.objectViewer"
      expression = "resource.name.startsWith('${local.objects}bundles/${h}/')"
    } },
    # Outside the components' folders, where DAG code could write a status of its own. A second
    # ship of one commit replaces the status, which takes the right to delete.
    { "${h}/ship-status" = {
      member     = var.host_accounts[h].host
      role       = "roles/storage.objectUser"
      expression = "resource.name.startsWith('${local.objects}ship-status/${h}/')"
    } },
    { for c in cs : "${h}/prefix/${c}" => {
      member     = var.host_accounts[h].runtime
      role       = "roles/storage.objectUser"
      expression = "resource.name.startsWith('${local.objects}${c}/') || api.getAttribute('storage.googleapis.com/objectListPrefix', '').startsWith('${c}/')"
    } },
    contains(cs, "mcp") ? { "${h}/dbt-records" = {
      member     = var.host_accounts[h].runtime
      role       = "roles/storage.objectViewer"
      expression = join(" || ", [for r in local.dbt_records : "resource.name == '${local.objects}${r}'"])
    } } : {},
  )]...)

  # The agent generates the database credentials on the setup host and Airflow's own keys on the
  # platform's, so both go to the host account. DAG code runs as the runtime account and must not
  # rewrite Airflow's keys; the MCP server rotates its two secrets under its runtime account.
  secret_writers = merge([for h, cs in local.host_components : merge(
    { for n in concat(
      h == local.setup_host ? local.generated_secrets : [],
      contains(cs, "platform") ? local.airflow_app_secrets : [],
      ) : "${h}/host/${n}" => {
      member = var.host_accounts[h].host, secret = n
    } },
    { for n in contains(cs, "mcp") ? local.rotated_secrets : [] : "${h}/runtime/${n}" => {
      member = var.host_accounts[h].runtime, secret = n
    } },
  )]...)
}

resource "google_storage_bucket_iam_member" "host" {
  for_each = local.bucket_bindings

  bucket = google_storage_bucket.artifacts.name
  role   = each.value.role
  member = "serviceAccount:${each.value.member}"

  condition {
    title      = "vecten-${replace(each.key, "/", "-")}"
    expression = each.value.expression
  }
}

resource "google_secret_manager_secret_iam_member" "writer" {
  for_each = local.secret_writers

  project   = var.gcp_project
  secret_id = google_secret_manager_secret.shell[each.value.secret].secret_id
  role      = "roles/secretmanager.secretVersionAdder"
  member    = "serviceAccount:${each.value.member}"
}

resource "google_secret_manager_secret_iam_member" "reader" {
  for_each = local.secret_writers

  project   = var.gcp_project
  secret_id = google_secret_manager_secret.shell[each.value.secret].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${each.value.member}"
}
