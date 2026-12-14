{{- define "idea.vaultAccount" -}}
{{ .root.Release.Name }}-{{ .component }}-vault
{{- end }}

{{- define "idea.vaultEnv" -}}
{{- $vault := .root.Values.vault -}}
- {name: IDEA_VAULT_ADDR, value: {{ required "vault.address is required for vault.mappings" $vault.address | quote }}}
- {name: IDEA_VAULT_K8S_ROLE, value: {{ include "idea.vaultAccount" . | quote }}}
- {name: IDEA_VAULT_K8S_JWT_FILE, value: /run/idea-vault/identity/token}
{{- if $vault.caConfigMap }}
- {name: IDEA_VAULT_CA_FILE, value: /run/idea-vault/ca/ca.crt}
{{- end }}
{{- range $name, $path := index $vault.mappings .component }}
{{- if not (has $name (list "OPENAI_API_KEY" "NYC_OPEN_DATA_APP_TOKEN" "IDEA_FINDER_PG_PASSWORD")) }}
{{- fail (printf "Unsupported Vault mapping %s" $name) }}
{{- end }}
- {name: {{ $name }}_VAULT, value: {{ required "Vault mapping must have a KV reference" $path | quote }}}
{{- end }}
{{- end }}

{{- define "idea.vaultMounts" -}}
- {name: vault-identity, mountPath: /run/idea-vault/identity, readOnly: true}
{{- if .root.Values.vault.caConfigMap }}
- {name: vault-ca, mountPath: /run/idea-vault/ca, readOnly: true}
{{- end }}
{{- end }}

{{- define "idea.vaultVolumes" -}}
- name: vault-identity
  projected:
    defaultMode: 0440
    sources:
      - serviceAccountToken:
          audience: idea-finder-vault
          expirationSeconds: 600
          path: token
{{- with .root.Values.vault.caConfigMap }}
- name: vault-ca
  configMap:
    name: {{ . | quote }}
    items:
      - {key: ca.crt, path: ca.crt}
{{- end }}
{{- end }}
