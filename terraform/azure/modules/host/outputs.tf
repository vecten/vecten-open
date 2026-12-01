output "name" {
  description = "VM name."
  value       = azurerm_linux_virtual_machine.this.name
}

output "instance_id" {
  description = "VM resource ID, which Run Command addresses."
  value       = azurerm_linux_virtual_machine.this.id
}

output "public_ip" {
  description = "Static public IP the hostnames point at."
  value       = azurerm_public_ip.this.ip_address
}

output "vm_size" {
  description = "Azure VM size."
  value       = azurerm_linux_virtual_machine.this.size
}

output "identity_ids" {
  description = "Identities attached to the VM."
  value       = azurerm_linux_virtual_machine.this.identity[0].identity_ids
}

output "identity_id" {
  description = "Resource ID of the host's identity."
  value       = azurerm_user_assigned_identity.this.id
}

output "principal_id" {
  description = "Object ID of the host's identity, which role assignments name."
  value       = azurerm_user_assigned_identity.this.principal_id
}

output "client_id" {
  description = "Client ID of the host's identity, which the VM asks instance metadata for tokens with."
  value       = azurerm_user_assigned_identity.this.client_id
}

output "tags" {
  description = "Tags on the VM."
  value       = azurerm_linux_virtual_machine.this.tags
}
