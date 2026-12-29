locals {
  blob      = "Microsoft.Storage/storageAccounts/blobServices/containers/blobs"
  blob_path = "@Resource[${local.blob}:path]"
  read_blob = "ActionMatches{'${local.blob}/read'} AND NOT SubOperationMatches{'Blob.List'}"
  list_blob = "ActionMatches{'${local.blob}/read'} AND SubOperationMatches{'Blob.List'}"
  # Every data action of the writer role other than reading and listing.
  blob_writes = ["write", "delete", "add/action", "move/action"]

  # The records vecten_shared.osi.revision reads: the commit dbt last built, when its last
  # build finished, and the relations the last full build made.
  dbt_records = [
    "platform/dbt/built_commit",
    "platform/dbt/build_finished_at",
    "platform/dbt/built_relations.json",
  ]

  # Every blob action only under the host's prefixes, and a listing only with a prefix under
  # one; a listing names no blob path, so it is bound by the prefix its request names. Azure
  # takes one assignment per scope, role and principal, so a host's prefixes share one.
  prefix_condition = { for h, cs in local.host_components : h => trimspace(<<-EOT
    (
     (
      !(${local.read_blob})
      ${join("\n      ", [for a in local.blob_writes : "AND !(ActionMatches{'${local.blob}/${a}'})"])}
     )
     OR
     (
      ${join(" OR ", [for c in cs : "${local.blob_path} StringStartsWith '${c}/'"])}
     )
    )
    AND
    (
     (
      !(${local.list_blob})
     )
     OR
     (
      ${join(" OR ", [for c in cs : "@Request[${local.blob}:prefix] StringStartsWith '${c}/'"])}
     )
    )
  EOT
  ) }

  container_id = azurerm_storage_container.env.id
  shell_ids    = { for n, s in azurerm_key_vault_secret.shell : n => s.resource_versionless_id }

  # Containers sign in as the VM's identity, and Key Vault has no role that only creates a
  # secret, so DAG code could write whatever its host may. The Airflow secrets are left out:
  # vecten ship generates them under the deploy identity.
  officer_secrets = {
    for h, cs in local.host_components : h => distinct(concat(
      h == local.setup_host ? local.generated_secrets : [],
      contains(cs, "mcp") ? local.rotated_secrets : [],
    ))
  }

  role_assignments = merge(
    merge([for h, cs in local.host_components : merge(
      { for c in cs : "${h}/vault/${c}" => {
        host = h, role = "Key Vault Secrets User", scope = data.azurerm_key_vault.scope[c].id, condition = null
      } },
      h == local.setup_host ? { "${h}/vault/setup" = {
        host = h, role = "Key Vault Secrets User", scope = data.azurerm_key_vault.scope["setup"].id, condition = null
      } } : {},
      # Storage Blob Data Contributor would also grant deleting and reconfiguring the container,
      # control-plane actions a condition cannot limit; the writer role holds blob data
      # actions only.
      { "${h}/blob" = {
        host = h, role = var.blob_writer_role_id, scope = local.container_id, condition = local.prefix_condition[h]
      } },
      # Its bundles, and for the MCP host the dbt records, in one assignment for the same reason.
      { "${h}/read" = {
        host = h, role = "Storage Blob Data Reader", scope = local.container_id,
        condition = join(" OR ", concat(
          ["(${local.blob_path} StringStartsWith 'bundles/${h}/')"],
          contains(cs, "mcp") ? [for r in local.dbt_records : "(${local.blob_path} StringEquals '${r}')"] : [],
        ))
      } },
      { for n in local.officer_secrets[h] : "${h}/secret/${n}" => {
        host = h, role = "Key Vault Secrets Officer", scope = local.shell_ids[n], condition = null
      } },
    )]...),
  )
}

# The deploy identity can create only these four roles, for service principals, inside the
# environment's group; anything wider fails at apply.
resource "azurerm_role_assignment" "host" {
  for_each = local.role_assignments

  scope                = each.value.scope
  role_definition_name = startswith(each.value.role, "/") ? null : each.value.role
  role_definition_id   = startswith(each.value.role, "/") ? each.value.role : null
  principal_id         = module.host[each.value.host].principal_id
  principal_type       = "ServicePrincipal"
  condition            = each.value.condition
  condition_version    = each.value.condition == null ? null : "2.0"
}
