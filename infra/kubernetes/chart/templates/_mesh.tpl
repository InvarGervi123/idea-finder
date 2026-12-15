{{- define "idea.workloadAccount" -}}
{{- if index .root.Values.vault.mappings .component -}}
{{ include "idea.vaultAccount" . }}
{{- else if .root.Values.mesh.enabled -}}
{{ .root.Release.Name }}-{{ .component }}
{{- else -}}
{{ .root.Release.Name }}
{{- end -}}
{{- end }}

{{- define "idea.meshLabels" -}}
{{- if .Values.mesh.enabled -}}
sidecar.istio.io/inject: "true"
idea-finder.io/mesh: {{ .Release.Name | quote }}
{{- end -}}
{{- end }}

{{- define "idea.meshIdentity" -}}
{{ printf "%s/%s" .root.Release.Namespace (include "idea.workloadAccount" .) | quote }}
{{- end -}}
