variable "admin_ip_cidr" {
  description = "Administrator public IPv4 address in CIDR format"
  type        = string

  validation {
    condition = (
      can(cidrnetmask(var.admin_ip_cidr)) &&
      endswith(var.admin_ip_cidr, "/32")
    )
    error_message = "Use a single IPv4 address with /32."
  }
}

# Restrictive subnet security list
resource "oci_core_security_list" "baseline" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.agricoop.id
  display_name   = "agricoop-baseline-sl"
}

# Network Security Group
resource "oci_core_network_security_group" "app" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.agricoop.id
  display_name   = "agricoop-app-nsg"
}

# SSH - administrator only
resource "oci_core_network_security_group_security_rule" "ssh" {
  network_security_group_id = oci_core_network_security_group.app.id
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = var.admin_ip_cidr
  source_type               = "CIDR_BLOCK"
  stateless                 = false

  tcp_options {
    destination_port_range {
      min = 22
      max = 22
    }
  }
}

# HTTP and HTTPS
resource "oci_core_network_security_group_security_rule" "web" {
  for_each = toset(["80", "443"])

  network_security_group_id = oci_core_network_security_group.app.id
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = "0.0.0.0/0"
  source_type               = "CIDR_BLOCK"
  stateless                 = false

  tcp_options {
    destination_port_range {
      min = tonumber(each.key)
      max = tonumber(each.key)
    }
  }
}

# Outbound traffic
resource "oci_core_network_security_group_security_rule" "egress" {
  network_security_group_id = oci_core_network_security_group.app.id
  direction                 = "EGRESS"
  protocol                  = "all"
  destination               = "0.0.0.0/0"
  destination_type          = "CIDR_BLOCK"
  stateless                 = false
}