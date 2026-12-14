# Access to metadata permits CAS rotation without granting reads of values.
path "idea-secrets/data/openai" {
  capabilities = ["create", "update"]
}
path "idea-secrets/data/nyc" {
  capabilities = ["create", "update"]
}
path "idea-secrets/data/postgresql" {
  capabilities = ["create", "update"]
}
path "idea-secrets/metadata/openai" {
  capabilities = ["read"]
}
path "idea-secrets/metadata/nyc" {
  capabilities = ["read"]
}
path "idea-secrets/metadata/postgresql" {
  capabilities = ["read"]
}
