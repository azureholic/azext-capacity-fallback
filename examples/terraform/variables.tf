variable "plan_path" {
  type        = string
  description = "Path to a valid capacity-fallback plan, relative to the Terraform working directory or absolute."
}

variable "python_executable" {
  type        = string
  description = "Python executable available on PATH, such as python on Windows or python3 on POSIX."
}

variable "location" {
  type        = string
  default     = null
  description = "Selected Azure location populated by the generated auto.tfvars file in deploy-wrapper mode."
}

variable "vm_size" {
  type        = string
  default     = null
  description = "Selected VM size populated by the generated auto.tfvars file in deploy-wrapper mode."
}

variable "availability_zones" {
  type        = list(number)
  default     = null
  description = "Selected logical zones; an empty list means regional placement."
}
