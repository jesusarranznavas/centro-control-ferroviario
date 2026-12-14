output "ui_url" {
  value = "http://${aws_instance.ccf.public_ip}:8501"
}

output "grafana_url" {
  value = "http://${aws_instance.ccf.public_ip}:3000"
}

output "grafana_password" {
  value     = random_password.grafana.result
  sensitive = true # terraform output -raw grafana_password
}

output "ssm_session" {
  value = "aws ssm start-session --target ${aws_instance.ccf.id} --region ${var.region}"
}
