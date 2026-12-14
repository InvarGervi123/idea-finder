# Vault operations

Idea Finder reads Vault Community Edition KV v2 through its HTTP API. The
integration adds no Python dependency, controller, paid feature, or Kubernetes
Secret for Vault login. Use an existing Vault or run a self-managed server with
integrated Raft storage. Local integration tests pin and checksum Vault 1.21.4.
Evaluate supported server versions and security advisories before deploying.

## Initialize and unseal

1. Put the Vault configuration, TLS key, and Raft data on operator-controlled
   storage. Use an HTTPS listener with a certificate matching the service DNS,
   a private listener or firewall allowlist, and persistent storage. Use
   Shamir unseal. If running in Kubernetes, give only the Vault server service
   account `system:auth-delegator` so it can perform TokenReview. Restrict Vault
   ingress to clients and operators. Use the Vault server's local rotating
   service-account token for reviews. A single-node configuration has this
   shape. Restrict the listener to the intended private interface in production.

   ```hcl
   api_addr      = "https://vault.example.internal:8200"
   cluster_addr  = "https://vault.example.internal:8201"
   disable_mlock = true

   storage "raft" {
     path    = "/var/lib/vault"
     node_id = "vault-1"
   }

   listener "tcp" {
     address       = "0.0.0.0:8200"
     tls_cert_file = "/etc/vault/tls/server.crt"
     tls_key_file  = "/etc/vault/tls/server.key"
   }
   ```

   With Raft and `disable_mlock`, disable swap or use encrypted swap.
2. From a trusted workstation set `VAULT_ADDR` and `VAULT_CACERT`. Run
   `vault operator init -key-shares=5 -key-threshold=3` once. Prefer the CLI's
   `-pgp-keys` and `-root-token-pgp-key` options to encrypt the output to
   custodians. Keep the five shares separate and off-host. Store or transmit
   initialization output only through approved encrypted channels.
3. Have three custodians run `vault operator unseal` using the hidden prompt.
   Repeat per restarted node. Run `vault status` to confirm unseal. Use the
   initial root token through `vault login`'s hidden prompt for provisioning.
   Establish a restricted admin identity, enable audit logging to protected
   storage with default HMAC redaction, and revoke the initial root token.
   Disable shell tracing and HTTP request/body debugging throughout operations.
4. Enable the dedicated KV mount and load policies from the repository root.

   ```sh
   vault secrets enable -path=idea-secrets kv-v2
   vault write idea-secrets/config cas_required=true max_versions=5
   for policy in infra/vault/policies/*.hcl; do
     name=${policy##*/}
     vault policy write "idea-${name%.hcl}" "$policy"
   done
   ```

   Policies grant exact data paths. Combine only the read policies used by a
   workload. The writer can read version metadata and write the three entries.
   Use a separate mount and cloned, scope-limited policies for each environment
   when sharing a Vault instance. Give each environment its own auth roles.
5. Prepare one protected file per value with no trailing newline, outside the
   checkout or under ignored `secrets/`. Seed each applicable entry with
   `vault kv put -mount=idea-secrets -cas=0 postgresql value=@/secure/pg-app`.
   Use the same form for `openai` and `nyc`. Set the initial `idea_app`
   database password to the same value through the deployment's existing
   bootstrap mechanism. PostgreSQL admin access stays separate.

See the [Vault configuration guide](https://developer.hashicorp.com/vault/docs/configuration)
and [Kubernetes auth guide](https://developer.hashicorp.com/vault/docs/auth/kubernetes).

## Consume credentials

An explicit `<NAME>_VAULT=mount/path#field` takes precedence over the existing
`<NAME>_FILE` and `<NAME>` values. The supported deployment mappings are
`OPENAI_API_KEY`, `NYC_OPEN_DATA_APP_TOKEN`, and `IDEA_FINDER_PG_PASSWORD`.
The PostgreSQL DSN holds connection parameters only. A configured mapping fails
closed on invalid configuration, denied access, missing data, or an unavailable
Vault. Existing running clients keep credentials in memory until recreated.
Requests use certificate verification and direct connections. They reject
redirects, so point at the active Vault endpoint or a service that forwards to
it. Plain HTTP is restricted to literal loopback addresses for local testing.

### Compose and native execution

Issue a policy-scoped periodic orphan token using a privileged issuer. For
example, this creates an app token for PostgreSQL only. Run it in a protected
shell where command output bypasses capture, and use a new file in the same
directory when replacing the token.

```sh
umask 077
vault token create -orphan -no-default-policy -period=1h \
  -policy=idea-read-postgresql -policy=idea-renew-self -field=token \
  > /secure/vault-client/token.new
mv /secure/vault-client/token.new /secure/vault-client/token
```

Put the Vault CA certificate in `ca.crt` in that directory. Make the directory
and files readable by the app UID/GID 10001 and by the host renewal service.
Mount only the client token and public CA there. Schedule renewal well before
expiry, for example every 20 minutes for a one-hour period, using a trusted local
service. Run the following command from an operator shell or timer whose account
can read the token. Alert on failure. On expiration or revocation issue a
replacement and atomically rename it into place. A new lookup opens the file
again.

```sh
VAULT_TOKEN="$(cat /secure/vault-client/token)" vault token renew >/dev/null
```

Set these nonsecret deployment variables and start the workloads. Omit the
PostgreSQL overlay and its mapping for SQLite. Set provider mappings only for
credentials the app uses.

```sh
export IDEA_VAULT_ADDR=https://vault.example.internal:8200
export IDEA_VAULT_CLIENT_DIR=/secure/vault-client
export IDEA_FINDER_PG_PASSWORD_VAULT='idea-secrets/postgresql#value'
docker compose -f compose.yaml -f compose.postgresql.yaml -f compose.vault.yaml up -d --build
```

For Kafka, include `compose.kafka.yaml` before the Vault overlays and add
`compose.vault-kafka.yaml` last. Set `IDEA_VAULT_WORKER_DIR` and
`IDEA_VAULT_PRODUCER_DIR` to distinct directories containing separately scoped
tokens. A native CLI uses the same mapping variables plus
`IDEA_VAULT_TOKEN_FILE` and optionally `IDEA_VAULT_CA_FILE`.

### Kubernetes, Helm, Kustomize and Argo CD

Configure Kubernetes auth at the standard mount from an operator session.
This example assumes Vault runs inside the target cluster. Use an actual API
server address and a dedicated reviewer configuration for external Vault.

```sh
vault auth enable kubernetes
vault write auth/kubernetes/config kubernetes_host=https://kubernetes.default.svc:443
vault write auth/kubernetes/role/idea-app-vault \
  bound_service_account_names=idea-app-vault \
  bound_service_account_namespaces=idea-finder \
  audience=idea-finder-vault token_type=batch token_ttl=2m token_max_ttl=2m \
  token_no_default_policy=true \
  token_policies=idea-read-openai,idea-read-nyc,idea-read-postgresql
```

Omit unused policies and corresponding mappings. Create analogous roles for
`<release>-kafka-worker-vault` and `<release>-kafka-producer-vault` if enabling
their mappings. The worker can use PostgreSQL and OpenAI, and the producer can
use NYC Open Data. Workloads authenticate with a projected 10-minute JWT that
kubelet rotates. Each lookup logs in again and uses a short-lived, nonrenewable
Vault token. Only configured workloads receive a projected token and Vault
network egress. Restrict each role to its exact service account and namespace.

Provision the CA ConfigMap in the application namespace
(`kubectl -n idea-finder create configmap vault-ca --from-file=ca.crt=/secure/vault-ca.crt`).
Set the profile's endpoint, port, peer selectors and KV paths for your install.
Build and pin the app image by digest for deployment. Use these entry points.

- Helm uses `helm upgrade --install idea infra/kubernetes/chart -n idea-finder -f infra/kubernetes/vault/values.yaml`.
- Kustomize uses `kubectl kustomize --enable-helm infra/kubernetes/vault`. Apply
  the rendered resources to the configured namespace.
- Argo CD uses [application-vault.yaml](../kubernetes/argocd/application-vault.yaml)
  with the existing AppProject. Update the Application source and app image.
  The example uses release `idea-finder`, so bind the Vault role and service
  account as `idea-finder-app-vault`. Provision Vault and the CA before syncing.

## Rotate and recover

For an API credential, create a new key with the provider, record the current
version using `vault kv metadata get -mount=idea-secrets openai`, and publish
using `vault kv put -mount=idea-secrets -cas=<current-version> openai value=@/secure/new-key`.
Verify a fresh client and restart long-lived consumers before revoking the old
key. A CAS conflict stops the write. Investigate other writers before retrying.

Coordinate PostgreSQL rotation during a maintenance window. Keep the last known
good password in protected operator storage and suspend archive jobs and ingestion.
Record the current KV version, stop persistent clients, and use
`psql`'s interactive `\password idea_app` as a database administrator. Verify a
fresh connection with the new password before publishing it with the KV CAS
command. Update the separately managed PostgreSQL bootstrap/archive secret or
files with the same value. The database uses its existing initialization files
only for first boot. Restart the app and worker to create fresh pools and run
readiness and an archive smoke test before resuming operations. PostgreSQL does
not need a restart or a recreated claim. If verification or publication fails,
keep traffic paused, restore the known-good database password interactively, and
reconcile the Vault version and archive inputs before resuming. If the new KV
version was published, restore the previous value from its protected file with
a CAS write against the latest version. Changing a PostgreSQL password does
not revoke existing connections. Stop old clients or terminate their sessions
when immediate revocation is required.

Take encrypted, off-host Raft snapshots with
`vault operator raft snapshot save /secure/idea-vault.snap`. Recovery requires
the original unseal shares as well as the snapshot, TLS material, and server
configuration. Rehearse restoring to an isolated Raft server before an outage.
In a replacement deployment, initialize and unseal the replacement cluster,
restore the snapshot (use `snapshot restore -force` when the replacement seal
keys differ), and unseal using the original shares. Verify auth roles, policies
and the active KV versions. Reconcile PostgreSQL and provider credentials with
their systems before reopening traffic. If emergency root access is required,
use `vault operator generate-root` with the unseal quorum, then revoke the
temporary token after recovery. See the [Raft operator commands](https://developer.hashicorp.com/vault/docs/commands/operator/raft).

Vault outages prevent mapped lookups and new client initialization. Running DB
pools can continue with their in-memory credential while PostgreSQL accepts it.
Vault KV v2 stores static credentials, so the operator coordinates their
rotation. Database bootstrap and archive jobs keep their existing file-backed
credentials, and the application never receives the PostgreSQL administrator
password.

## Verify locally

Run `python -m pytest -q tests/test_vault.py`. Set `IDEA_TEST_VAULT_BIN` to
the checksum-verified Vault 1.21.4 executable for the real-server test. The
fixture runs a disposable loopback dev server solely for testing and discards
server output. Production uses persistent Raft storage and TLS.
