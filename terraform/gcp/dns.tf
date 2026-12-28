resource "google_dns_record_set" "hostname" {
  for_each = merge(
    { for c in local.components : local.hostname_of[c] => local.host_of[c] },
    local.service_hostname_of,
  )

  project      = local.dns_zone_project
  managed_zone = var.dns_zone_name
  name         = "${each.key}."
  type         = "A"
  ttl          = 60
  rrdatas      = [module.host[each.value].public_ip]
}
