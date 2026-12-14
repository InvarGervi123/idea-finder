{{- define "idea.kafkaPodSecurity" -}}
runAsNonRoot: true
runAsUser: {{ . }}
runAsGroup: {{ . }}
fsGroup: {{ . }}
fsGroupChangePolicy: OnRootMismatch
seccompProfile: {type: RuntimeDefault}
{{- end }}

{{- define "idea.kafkaContainerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: {drop: [ALL]}
{{- end }}

{{- define "idea.kafkaEnv" -}}
- {name: IDEA_KAFKA_BROKERS, value: "{{ .Release.Name }}-kafka:9092"}
- {name: IDEA_KAFKA_TOPIC, value: {{ .Values.kafka.topic | quote }}}
- {name: IDEA_KAFKA_DLQ, value: {{ .Values.kafka.deadLetter | quote }}}
- {name: IDEA_KAFKA_GROUP, value: {{ .Values.kafka.group | quote }}}
- {name: IDEA_KAFKA_PARTITIONS, value: {{ .Values.kafka.partitions | quote }}}
- {name: IDEA_KAFKA_ATTEMPTS, value: {{ .Values.kafka.attempts | quote }}}
{{- if .Values.tracing.enabled }}
- {name: OTEL_EXPORTER_OTLP_TRACES_ENDPOINT, value: "http://idea-otel-collector:4318/v1/traces"}
- {name: IDEA_FINDER_TRACE_SAMPLE_RATIO, value: {{ .Values.tracing.sampleRatio | quote }}}
{{- end }}
{{- end }}

{{- define "idea.kafkaJob" -}}
{{- $root := .root }}
{{- $producer := eq .component "kafka-producer" }}
metadata:
  labels:
    {{- include "idea.selector" . | nindent 4 }}
    idea-finder.io/kafka-client: {{ $root.Release.Name }}
    {{- if $producer }}
    idea-finder.io/kafka-traced: {{ $root.Release.Name }}
    {{- end }}
spec:
  serviceAccountName: {{ $root.Release.Name }}
  automountServiceAccountToken: false
  enableServiceLinks: false
  restartPolicy: Never
  securityContext:
    {{- include "idea.kafkaPodSecurity" 10001 | nindent 4 }}
  containers:
    - name: stream
      image: {{ $root.Values.app.image | quote }}
      imagePullPolicy: {{ $root.Values.app.imagePullPolicy }}
      {{- if $producer }}
      command: [idea-finder-stream, produce, --source, {{ $root.Values.kafka.producer.source | quote }}]
      {{- else }}
      command: [idea-finder-stream, topics]
      {{- end }}
      securityContext:
        {{- include "idea.kafkaContainerSecurity" . | nindent 8 }}
      resources:
        requests: {cpu: 50m, memory: 48Mi}
        limits: {cpu: 500m, memory: 192Mi}
      env:
        {{- include "idea.kafkaEnv" $root | nindent 8 }}
        {{- if and $producer $root.Values.kafka.producer.existingSecret }}
        - {name: NYC_OPEN_DATA_APP_TOKEN_FILE, value: /run/stream-secret/nyc_open_data_token}
      volumeMounts:
        - {name: credentials, mountPath: /run/stream-secret, readOnly: true}
  volumes:
    - name: credentials
      secret:
        secretName: {{ $root.Values.kafka.producer.existingSecret }}
        defaultMode: 0440
        items:
          - {key: nyc_open_data_token, path: nyc_open_data_token}
        {{- end }}
{{- end }}
