{{- define "idea.selector" -}}
app.kubernetes.io/name: idea-finder
app.kubernetes.io/instance: {{ .root.Release.Name | quote }}
app.kubernetes.io/component: {{ .component | quote }}
{{- end -}}

{{- define "idea.components" -}}
app: {port: 8000, ready: /readyz, live: /healthz, uid: 10001, gid: 10001, path: /var/lib/idea-finder}
{{ if .Values.ollama.enabled -}}
ollama: {port: 11434, ready: /api/tags, live: /, uid: 10001, gid: 10001, path: /models}
{{ end -}}
{{ if .Values.monitoring.enabled -}}
prometheus: {port: 9090, ready: /-/ready, live: /-/healthy, uid: 65532, gid: 65532, path: /home/nonroot/data}
grafana: {port: 3000, ready: /api/health, live: /api/health, uid: 472, gid: 472, path: /var/lib/grafana}
{{ end -}}
{{- end -}}

{{- define "idea.pgPodSecurity" -}}
runAsNonRoot: true
runAsUser: 999
runAsGroup: 999
fsGroup: 999
fsGroupChangePolicy: OnRootMismatch
seccompProfile: {type: RuntimeDefault}
{{- end }}

{{- define "idea.pgContainerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end }}

{{- define "idea.pgAppSecret" -}}
- name: app
  secret:
    secretName: {{ . }}
    defaultMode: 0440
    items:
      - {key: app-password, path: password}
{{- end }}

{{- define "idea.pgClaim" }}
{{- if not .storage.existingClaim }}
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: {{ .name }}
  annotations:
    helm.sh/resource-policy: keep
    argocd.argoproj.io/sync-options: Prune=false,Delete=false
spec:
  accessModes: [ReadWriteOnce]
  {{- if ne .storage.storageClassName nil }}
  storageClassName: {{ .storage.storageClassName | quote }}
  {{- end }}
  resources:
    requests:
      storage: {{ .storage.size }}
{{- end }}
{{- end }}

{{- define "idea.pgPrepareArchive" -}}
backoffLimit: 1
activeDeadlineSeconds: 180
template:
  spec:
    serviceAccountName: {{ .root.Release.Name }}
    automountServiceAccountToken: false
    enableServiceLinks: false
    restartPolicy: Never
    securityContext:
      {{- include "idea.pgPodSecurity" . | nindent 6 }}
    containers:
      - name: prepare
        image: {{ .root.Values.postgresql.image | quote }}
        command: [sh, -ec, 'umask 077; mkdir -p /backups/archives']
        securityContext:
          {{- include "idea.pgContainerSecurity" . | nindent 10 }}
        resources:
          requests: {cpu: 10m, memory: 16Mi}
          limits: {cpu: 100m, memory: 64Mi}
        volumeMounts:
          - {name: backups, mountPath: /backups}
    volumes:
      - name: backups
        persistentVolumeClaim:
          claimName: {{ .claim }}
{{- end }}
