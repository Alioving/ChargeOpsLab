# Reference design for Sydney. It has not been applied. Applying it costs money.
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.region
}

variable "region" {
  type    = string
  default = "ap-southeast-2"
}
variable "vpc_id" { type = string }
variable "private_subnets" {
  type        = list(string)
  description = "Need a NAT gateway or VPC endpoints for ECR, logs, Secrets Manager and Bedrock"
}
variable "caller_security_group" {
  type        = string
  description = "Only this group, such as an internal load balancer, may call the service"
}
variable "image" {
  type        = string
  description = "Image pinned by digest"
}
variable "bedrock_model_id" { type = string }
variable "bedrock_resource_arns" {
  type        = list(string)
  description = "Exact model or inference profile ARNs. Cross-region profiles can leave Australia."
}
variable "input_usd_per_mtok" { type = number }
variable "output_usd_per_mtok" { type = number }
variable "api_keys_secret_arn" { type = string }
variable "database_cidr" { type = string }
variable "database_url_secret_arn" {
  type        = string
  description = "Secret holding a PostgreSQL URL. The database needs the pgvector extension."
}

resource "aws_cloudwatch_log_group" "app" {
  name              = "/chargeops/app"
  retention_in_days = 30
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# Execution role: used by ECS to pull the image, write logs and read the secret.
resource "aws_iam_role" "execution" {
  name               = "chargeops-execution"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}
resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}
data "aws_iam_policy_document" "secret" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [var.api_keys_secret_arn, var.database_url_secret_arn]
  }
}
resource "aws_iam_role_policy" "secret" {
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.secret.json
}

# Task role: what our own code may do. It may call one model and nothing else.
resource "aws_iam_role" "task" {
  name               = "chargeops-task"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}
data "aws_iam_policy_document" "bedrock" {
  statement {
    actions   = ["bedrock:InvokeModel"]
    resources = var.bedrock_resource_arns
  }
}
resource "aws_iam_role_policy" "bedrock" {
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.bedrock.json
}

resource "aws_security_group" "app" {
  name_prefix = "chargeops-"
  vpc_id      = var.vpc_id
  ingress {
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [var.caller_security_group]
  }
  egress {
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = [var.database_cidr]
  }
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_ecs_cluster" "app" {
  name = "chargeops"
}

resource "aws_ecs_task_definition" "app" {
  family                   = "chargeops"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name         = "app"
    image        = var.image
    essential    = true
    portMappings = [{ containerPort = 8000 }]
    environment = [
      { name = "APP_ENV", value = "production" },
      { name = "AI_PROVIDER", value = "bedrock" },
      { name = "AWS_REGION", value = var.region },
      { name = "BEDROCK_MODEL_ID", value = var.bedrock_model_id },
      { name = "COST_INPUT_USD_PER_MTOK", value = tostring(var.input_usd_per_mtok) },
      { name = "COST_OUTPUT_USD_PER_MTOK", value = tostring(var.output_usd_per_mtok) },
    ]
    secrets = [
      { name = "API_KEYS_JSON", valueFrom = var.api_keys_secret_arn },
      { name = "DATABASE_URL", valueFrom = var.database_url_secret_arn },
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.app.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "app"
      }
    }
  }])
}

# Two tasks can run because audit, budget and approvals are in PostgreSQL.
# The database itself is not created here. The rules engine still keeps its CSV inbox on local disk.
resource "aws_ecs_service" "app" {
  name            = "chargeops"
  cluster         = aws_ecs_cluster.app.id
  task_definition = aws_ecs_task_definition.app.arn
  desired_count   = 2
  launch_type     = "FARGATE"
  network_configuration {
    subnets         = var.private_subnets
    security_groups = [aws_security_group.app.id]
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
}
