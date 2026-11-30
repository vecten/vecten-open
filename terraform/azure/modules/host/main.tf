locals {
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    compose_plugin_version = var.compose_plugin_version
    buildx_plugin_version  = var.buildx_plugin_version
    certbot_image          = var.certbot_image
    postgres_major         = var.postgres_major
  })
}

# The host's only identity: role assignments in the root give it its scope's vaults and
# its blob prefixes, and the VM agent and the containers take tokens for it from the instance
# metadata service.
resource "azurerm_user_assigned_identity" "this" {
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags
}

resource "azurerm_public_ip" "this" {
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  sku                 = "Standard"
  allocation_method   = "Static"
  tags                = var.tags
}

resource "azurerm_network_interface" "this" {
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags

  ip_configuration {
    name                          = "primary"
    subnet_id                     = var.subnet_id
    private_ip_address_allocation = "Dynamic"
    public_ip_address_id          = azurerm_public_ip.this.id
  }
}

# Azure requires a login key or password on a Linux VM. This public key's private half was
# discarded when it was made, password login is off and port 22 is closed, so the VM takes no
# login; a key generated here would put its private half in state.
resource "azurerm_linux_virtual_machine" "this" {
  name                            = var.name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  size                            = var.vm_size
  admin_username                  = "vecten"
  disable_password_authentication = true
  network_interface_ids           = [azurerm_network_interface.this.id]
  custom_data                     = base64encode(local.user_data)
  tags                            = var.tags

  admin_ssh_key {
    username   = "vecten"
    public_key = file("${path.module}/no_login.pub")
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.this.id]
  }

  os_disk {
    name                 = var.name
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
    disk_size_gb         = var.os_disk_size_gb
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }

  # A change to custom data makes Azure replace the VM, and with it the OS disk holding the
  # named volumes; cloud-init reads custom data at first boot only, and the agent installs a
  # plugin version that differs when it ships.
  lifecycle {
    ignore_changes = [custom_data]
  }
}
