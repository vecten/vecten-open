# One network for the hosts and the database instances' private endpoints. The security group
# filters traffic from outside the network only, so inside it every host reaches every
# instance; the database credentials are the gate.
resource "azurerm_virtual_network" "this" {
  name                = local.name_prefix
  resource_group_name = var.resource_group_name
  location            = var.region
  address_space       = ["10.20.0.0/16"]
  tags                = local.tags
}

resource "azurerm_subnet" "hosts" {
  name                 = "hosts"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = ["10.20.1.0/24"]
}

resource "azurerm_subnet" "endpoints" {
  name                 = "endpoints"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = ["10.20.2.0/24"]
}

# Port 80 serves only the certificate challenge and a redirect; 22 stays closed, because
# ship runs through Run Command.
resource "azurerm_network_security_group" "hosts" {
  name                = "${local.name_prefix}-hosts"
  resource_group_name = var.resource_group_name
  location            = var.region
  tags                = local.tags

  security_rule {
    name                       = "web"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_address_prefix      = "Internet"
    source_port_range          = "*"
    destination_address_prefix = "*"
    destination_port_ranges    = ["80", "443"]
  }
}

resource "azurerm_subnet_network_security_group_association" "hosts" {
  subnet_id                 = azurerm_subnet.hosts.id
  network_security_group_id = azurerm_network_security_group.hosts.id
}
