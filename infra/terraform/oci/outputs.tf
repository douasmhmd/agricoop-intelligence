output "instance_public_ip" {
  description = "Public IP of the AgriCoop server"
  value       = oci_core_instance.app.public_ip
}

output "instance_private_ip" {
  description = "Private IP of the AgriCoop server"
  value       = oci_core_instance.app.private_ip
}

output "instance_id" {
  description = "OCID of the application server"
  value       = oci_core_instance.app.id
}

output "selected_image" {
  description = "Selected Ubuntu ARM64 image"
  value       = data.oci_core_images.ubuntu.images[0].display_name
}

output "ssh_command" {
  description = "Command to connect to the VM"
  value       = "ssh -i \"%USERPROFILE%\\.oci\\agricoop_ssh\" ubuntu@${oci_core_instance.app.public_ip}"
}