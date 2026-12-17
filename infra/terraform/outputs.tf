output "service_url" {
  description = "Cloud Run URL for the deployed Doggocation Planner web service."
  value       = google_cloud_run_v2_service.doggocation_web.uri
}

output "service_account_email" {
  description = "Dedicated runtime service account email."
  value       = google_service_account.doggocation_runtime.email
}
