terraform {
  required_version = ">= 1.6.0"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "~> 9.14.0"
    }
  }
}

provider "oci" {
  auth                = "APIKey"
  config_file_profile = "DEFAULT"
  region = var.oci_region
}
variable "oci_region" {
  description = "OCI deployment region"
  type        = string
  default     = "af-casablanca-1"
}

variable "compartment_id" {
  description = "AgriCoop compartment OCID"
  type        = string
}

data "oci_identity_availability_domains" "available" {
  compartment_id = var.compartment_id
}

output "availability_domains" {
  value = data.oci_identity_availability_domains.available.availability_domains[*].name
}
data "oci_core_vcns" "existing" {
  compartment_id = var.compartment_id
}

output "existing_vcns" {
  value = data.oci_core_vcns.existing.virtual_networks[*].display_name
}