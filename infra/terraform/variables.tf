variable "region" {
  description = "Región de AWS"
  type        = string
  default     = "eu-west-1" # Irlanda (eu-south-2, España, requiere activarla en la cuenta)
}

variable "instance_type" {
  description = "Tipo de instancia. Ollama con un modelo de 8B necesita unos 16 GB de RAM."
  type        = string
  default     = "t3.xlarge"
}

variable "allowed_cidr" {
  description = "Tu IP pública en formato CIDR (p. ej. 203.0.113.10/32). Solo ella podrá abrir la UI y Grafana."
  type        = string
  validation {
    condition     = can(cidrhost(var.allowed_cidr, 0)) && var.allowed_cidr != "0.0.0.0/0"
    error_message = "Indica una IP concreta (/32). No se permite abrir a todo Internet."
  }
}

variable "repo_url" {
  description = "URL HTTPS del repositorio público de GitHub"
  type        = string
}

variable "data_mode" {
  description = "live u offline"
  type        = string
  default     = "live"
}

variable "ollama_model" {
  description = "Modelo de Ollama con soporte de tools"
  type        = string
  default     = "qwen3:8b"
}
