# Find the latest compatible Ubuntu ARM64 image
data "oci_core_images" "ubuntu" {
  compartment_id           = var.compartment_id
  operating_system         = "Canonical Ubuntu"
  operating_system_version = "24.04"
  shape                    = "VM.Standard.A1.Flex"
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

# AgriCoop application server
resource "oci_core_instance" "app" {
  compartment_id      = var.compartment_id
  availability_domain = data.oci_identity_availability_domains.available.availability_domains[0].name
  display_name        = "agricoop-app-server"
  shape               = "VM.Standard.A1.Flex"

  shape_config {
  ocpus         = 2
  memory_in_gbs = 12
 }

  create_vnic_details {
    subnet_id        = oci_core_subnet.public.id
    assign_public_ip = true
    hostname_label   = "agricoop-app"

    nsg_ids = [
      oci_core_network_security_group.app.id
    ]
  }

  source_details {
    source_type             = "image"
    source_id               = data.oci_core_images.ubuntu.images[0].id
    boot_volume_size_in_gbs = 50
  }

  metadata = {
    ssh_authorized_keys = file(pathexpand("~/.oci/agricoop_ssh.pub"))
    user_data           = filebase64("${path.module}/cloud-init.yaml")
  }

  freeform_tags = {
    Project     = "AgriCoop Intelligence"
    Environment = "MVP"
    ManagedBy   = "Terraform"
    Cloud       = "OCI"
  }
}
data "oci_identity_fault_domains" "available" {
  compartment_id = var.compartment_id

  availability_domain = data.oci_identity_availability_domains.available.availability_domains[0].name
}

output "available_fault_domains" {
  value = data.oci_identity_fault_domains.available.fault_domains[*].name
}