{{- define "idea.gatewayConfig" -}}
_format_version: "3.0"
services:
  - name: idea-finder
    url: http://{{ .Release.Name }}-app.{{ .Release.Namespace }}.svc.{{ .Values.mesh.clusterDomain }}:8000
    retries: 0
    connect_timeout: 5000
    read_timeout: 15000
    write_timeout: 15000
    routes:
      - name: idea-finder-read
        methods: [GET, HEAD]
        paths: ["~^/$", "~^/healthz$", "~^/readyz$"]
        strip_path: false
    plugins:
      - name: key-auth
        config:
          key_names: [apikey]
          key_in_query: false
          key_in_body: false
          hide_credentials: true
      - name: rate-limiting
        config:
          minute: {{ .Values.gateway.requestsPerMinute }}
          limit_by: consumer
          policy: local
          fault_tolerant: false
{{- if .Values.monitoring.enabled }}
plugins:
  - name: prometheus
    config:
      status_code_metrics: true
{{- end }}
{{- end }}
