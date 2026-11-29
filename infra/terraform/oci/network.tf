# Virtual Cloud Network
resource "oci_core_vcn" "agricoop" {
  compartment_id = var.compartment_id
  cidr_blocks    = ["10.0.0.0/16"]
  display_name   = "agricoop-vcn"
  dns_label      = "agricoop"
}

# Internet Gateway
resource "oci_core_internet_gateway" "agricoop" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.agricoop.id
  display_name   = "agricoop-igw"
  enabled        = true
}

# Route Table
resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.agricoop.id
  display_name   = "agricoop-public-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.agricoop.id
  }
}

# Public Subnet
resource "oci_core_subnet" "public" {
  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.agricoop.id
  cidr_block                 = "10.0.1.0/24"
  display_name               = "agricoop-public-subnet"
  dns_label                  = "public"
  route_table_id             = oci_core_route_table.public.id
  prohibit_public_ip_on_vnic = false

  security_list_ids = [
    oci_core_security_list.baseline.id
  ]
}