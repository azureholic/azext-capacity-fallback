terraform {
  required_version = ">= 1.4.0"

  required_providers {
    external = {
      source  = "hashicorp/external"
      version = "~> 2.3"
    }
  }
}

data "external" "placement" {
  program = [var.python_executable, "${path.module}/preflight_external.py"]

  query = {
    plan_path = var.plan_path
  }
}

locals {
  availability_zones = jsondecode(data.external.placement.result.zones)
}

output "placement" {
  value = {
    location          = data.external.placement.result.location
    vmSize            = data.external.placement.result.vmSize
    availabilityZones = local.availability_zones
    outcome           = data.external.placement.result.outcome
  }
}
