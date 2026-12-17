resource "google_service_account" "doggocation_runtime" {
  account_id   = "doggocation-planner-sa"
  display_name = "Doggocation Planner Runtime Service Account"
}

resource "google_secret_manager_secret" "gemini_api_key" {
  secret_id = var.gemini_api_key_secret_id

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_iam_member" "secret_accessor" {
  secret_id = google_secret_manager_secret.gemini_api_key.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.doggocation_runtime.email}"
}

resource "google_project_iam_member" "trace_agent" {
  project = var.project_id
  role    = "roles/cloudtrace.agent"
  member  = "serviceAccount:${google_service_account.doggocation_runtime.email}"
}

resource "google_project_iam_member" "log_writer" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.doggocation_runtime.email}"
}

resource "google_project_iam_member" "dlp_user" {
  project = var.project_id
  role    = "roles/dlp.user"
  member  = "serviceAccount:${google_service_account.doggocation_runtime.email}"
}

resource "google_cloud_run_v2_service" "doggocation_web" {
  name     = "doggocation-planner"
  location = var.region

  template {
    service_account = google_service_account.doggocation_runtime.email

    containers {
      image = var.image_uri

      ports {
        container_port = 8080
      }

      env {
        name = "GOOGLE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.gemini_api_key.secret_id
            version = "latest"
          }
        }
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }

      env {
        name  = "DOGGOCATION_COORDINATOR_MODEL"
        value = var.coordinator_model
      }

      env {
        name  = "DOGGOCATION_RESEARCH_MODEL"
        value = var.research_model
      }

      env {
        name  = "DOGGOCATION_SESSION_BACKEND"
        value = var.session_backend
      }

      env {
        name  = "DOGGOCATION_TRACE_EXPORT"
        value = "cloud"
      }

      env {
        name  = "DOGGOCATION_MASKING"
        value = "cloud"
      }

      env {
        name  = "DOGGOCATION_HOST"
        value = "0.0.0.0"
      }

      resources {
        limits = {
          cpu    = "2"
          memory = "1Gi"
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.secret_accessor,
    google_project_iam_member.trace_agent,
    google_project_iam_member.log_writer,
    google_project_iam_member.dlp_user,
  ]
}
