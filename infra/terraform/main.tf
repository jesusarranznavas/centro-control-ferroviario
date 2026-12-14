# Una EC2 con todo el docker compose (ollama incluido). Es para una demo, no para producción.
# cp terraform.tfvars.example terraform.tfvars, terraform init, terraform apply
# y terraform destroy al acabar, que la t3.xlarge se paga por horas.

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      Project   = "centro-control-ferroviario"
      ManagedBy = "terraform"
    }
  }
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
}

# solo se abren la ui y grafana, y solo para tu IP
resource "aws_security_group" "ccf" {
  name_prefix = "ccf-"
  description = "Centro de control ferroviario: UI y Grafana solo desde la IP permitida"

  ingress {
    description = "Interfaz Streamlit"
    from_port   = 8501
    to_port     = 8501
    protocol    = "tcp"
    cidr_blocks = [var.allowed_cidr]
  }
  ingress {
    description = "Grafana"
    from_port   = 3000
    to_port     = 3000
    protocol    = "tcp"
    cidr_blocks = [var.allowed_cidr]
  }
  egress {
    # sin tildes, AWS no las acepta aqui
    description = "Salida a Internet (APIs de datos, imagenes y modelos)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# acceso por SSM en vez de SSH
resource "aws_iam_role" "ccf" {
  name_prefix = "ccf-ec2-"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ec2.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.ccf.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "ccf" {
  name_prefix = "ccf-"
  role        = aws_iam_role.ccf.name
}

resource "aws_instance" "ccf" {
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  vpc_security_group_ids = [aws_security_group.ccf.id]
  iam_instance_profile   = aws_iam_instance_profile.ccf.name

  root_block_device {
    volume_size = 60 # imágenes Docker + modelos de Ollama
    volume_type = "gp3"
    encrypted   = true
  }

  metadata_options {
    http_tokens = "required" # IMDSv2
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    repo_url          = var.repo_url
    data_mode         = var.data_mode
    ollama_model      = var.ollama_model
    postgres_password = random_password.db.result
    grafana_password  = random_password.grafana.result
  })

  tags = { Name = "ccf-demo" }
}

resource "random_password" "db" {
  length  = 24
  special = false
}

resource "random_password" "grafana" {
  length  = 20
  special = false
}
