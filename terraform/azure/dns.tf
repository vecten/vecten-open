resource "azurerm_dns_a_record" "hostname" {
  for_each = merge(
    { for c in local.components : local.hostname_of[c] => local.host_of[c] },
    local.service_hostname_of,
  )

  name                = trimsuffix(each.key, ".${var.dns_zone}")
  zone_name           = var.dns_zone
  resource_group_name = var.dns_zone_resource_group
  ttl                 = 60
  records             = [module.host[each.value].public_ip]
  tags                = local.tags
}
