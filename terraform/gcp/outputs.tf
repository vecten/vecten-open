output "environment" {
  description = "Environment name."
  value       = var.environment
}

output "region" {
  description = "Google Cloud region of the environment."
  value       = var.region
}

output "hosts" {
  description = "Per host key (platform, mcp or main): VM self link, static public IP, components, built-in hostnames and service hostnames."
  value = {
    for h, m in module.host : h => {
      instance_id       = m.instance_id
      public_ip         = m.public_ip
      components        = tolist(local.host_components[h])
      hostnames         = tolist(local.host_hostnames[h])
      service_hostnames = tolist(local.host_service_hostnames[h])
    }
  }
}

output "setup_host" {
  description = "Host key of the one VM that reads the admin secrets and runs the setup SQL."
  value       = local.setup_host
}

output "bucket" {
  description = "The environment's bucket as gs://<bucket>: bundles, per-component prefixes, Airflow logs and dbt artifacts."
  value       = "gs://${google_storage_bucket.artifacts.name}"
}

output "secret_prefix" {
  description = "Prefix of the environment's secrets; the secret NAME of scope s is <prefix>-<s>-<NAME>."
  value       = local.secret_prefix
}

output "postgres" {
  description = "Per instance key (state, warehouse): name in the server certificate, databases, the name of its SETUP_<KEY>_ADMIN_PASSWORD secret, and the private address, which clients take separately because the name does not resolve."
  value = {
    for k, m in module.postgres : k => {
      host          = m.host
      port          = m.port
      databases     = tolist(local.instances[k].databases)
      master_secret = "SETUP_${upper(k)}_ADMIN_PASSWORD"
      address       = m.address
    }
  }
}
