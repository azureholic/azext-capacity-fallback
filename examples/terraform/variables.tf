variable "plan_path" {
  type        = string
  description = "Path to a valid capacity-fallback plan, relative to the Terraform working directory or absolute."
}

variable "python_executable" {
  type        = string
  description = "Python executable available on PATH, such as python on Windows or python3 on POSIX."
}
