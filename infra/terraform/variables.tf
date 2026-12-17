variable "project_id" {
  description = "Google Cloud project ID for deployment."
  type        = string
}

variable "region" {
  description = "Google Cloud Run deployment region."
  type        = string
  default     = "europe-west1"
}

variable "image_uri" {
  description = "Container image URI pushed to Artifact Registry."
  type        = string
}

variable "gemini_api_key_secret_id" {
  description = "Secret Manager secret ID holding the Gemini API key."
  type        = string
  default     = "doggocation-gemini-api-key"
}

variable "coordinator_model" {
  description = "Coordinator Gemini model identifier."
  type        = string
  default     = "gemini-3.1-pro-preview"
}

variable "research_model" {
  description = "Research specialist Gemini model identifier."
  type        = string
  default     = "gemini-3-flash-preview"
}

variable "session_backend" {
  description = "Session store backend (sqlite, postgres, or vertex)."
  type        = string
  default     = "sqlite"
}
