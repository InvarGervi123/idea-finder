package main

import rego.v1

pod_specs contains {"target": target, "spec": spec} if {
	# The empty path is the document itself. Alternating items/index paths are List entries.
	walk(input, [path, obj])
	count(path) % 2 == 0
	every index, segment in path {
		list_segment(index, segment)
	}
	[target, spec] := workload(obj)
}

list_segment(index, segment) if {
	index % 2 == 0
	segment == "items"
}

list_segment(index, segment) if {
	index % 2 == 1
	is_number(segment)
}

workload(obj) := [target, spec] if {
	path := {
		"Pod": ["spec"],
		"Deployment": ["spec", "template", "spec"],
		"Rollout": ["spec", "template", "spec"],
		"StatefulSet": ["spec", "template", "spec"],
		"DaemonSet": ["spec", "template", "spec"],
		"ReplicaSet": ["spec", "template", "spec"],
		"ReplicationController": ["spec", "template", "spec"],
		"Job": ["spec", "template", "spec"],
		"CronJob": ["spec", "jobTemplate", "spec", "template", "spec"],
	}[obj.kind]
	spec := object.get(obj, path, {})
	target := sprintf("k8s/%s/%s/%s", [obj.kind, object.get(obj, ["metadata", "namespace"], "default"), obj.metadata.name])
}

findings contains {"rule": "K8S_POD_ISOLATION", "target": pod.target, "message": message} if {
	some pod in pod_specs
	some flag in ["hostNetwork", "hostPID", "hostIPC"]
	pod.spec[flag] == true
	message := sprintf("%s must be disabled", [flag])
}

findings contains {"rule": "K8S_HOST_PATH", "target": pod.target, "message": message} if {
	some pod in pod_specs
	some volume in pod.spec.volumes
	is_object(volume.hostPath)
	message := sprintf("volume %s mounts a host path", [volume.name])
}

containers contains {"target": target, "pod_security": pod_security, "container": container, "field": field} if {
	some pod in pod_specs
	some field in ["containers", "initContainers", "ephemeralContainers"]
	some container in pod.spec[field]
	target := sprintf("%s/%s/%s", [pod.target, field, container.name])
	pod_security := object.get(pod.spec, "securityContext", {})
}

findings contains {"rule": "K8S_PRIVILEGED", "target": item.target, "message": "privileged mode must be disabled"} if {
	some item in containers
	security := object.get(item.container, "securityContext", {})
	security.privileged == true
}

findings contains {"rule": "K8S_ESCALATION", "target": item.target, "message": "allowPrivilegeEscalation must be false"} if {
	some item in containers
	security := object.get(item.container, "securityContext", {})
	object.get(security, "allowPrivilegeEscalation", true) != false
}

findings contains {"rule": "K8S_ROOT_FILESYSTEM", "target": item.target, "message": "readOnlyRootFilesystem must be true"} if {
	some item in containers
	security := object.get(item.container, "securityContext", {})
	object.get(security, "readOnlyRootFilesystem", false) != true
}

findings contains {"rule": "K8S_CAPABILITIES", "target": item.target, "message": "drop ALL Linux capabilities"} if {
	some item in containers
	security := object.get(item.container, "securityContext", {})
	not "ALL" in object.get(security, ["capabilities", "drop"], [])
}

findings contains {"rule": "K8S_CAPABILITIES", "target": item.target, "message": "added Linux capabilities are forbidden"} if {
	some item in containers
	security := object.get(item.container, "securityContext", {})
	count(object.get(security, ["capabilities", "add"], [])) > 0
}

findings contains {"rule": "K8S_NON_ROOT", "target": item.target, "message": "the effective runAsNonRoot must be true"} if {
	some item in containers
	security := object.get(item.container, "securityContext", {})
	pod := item.pod_security
	object.get(security, "runAsNonRoot", object.get(pod, "runAsNonRoot", false)) != true
}

findings contains {"rule": "K8S_NON_ROOT", "target": item.target, "message": "the effective user must not be root"} if {
	some item in containers
	security := object.get(item.container, "securityContext", {})
	pod := item.pod_security
	object.get(security, "runAsUser", object.get(pod, "runAsUser", -1)) == 0
}

findings contains {"rule": "K8S_SECCOMP", "target": item.target, "message": "the effective seccomp profile must be RuntimeDefault or Localhost"} if {
	some item in containers
	security := object.get(item.container, "securityContext", {})
	pod := item.pod_security
	profile := object.get(security, "seccompProfile", object.get(pod, "seccompProfile", {}))
	not object.get(profile, "type", "") in {"RuntimeDefault", "Localhost"}
}

findings contains {"rule": "K8S_RESOURCES", "target": item.target, "message": message} if {
	some item in containers
	item.field != "ephemeralContainers"
	some level in ["requests", "limits"]
	some resource in ["cpu", "memory"]
	not positive_quantity(object.get(item.container, ["resources", level, resource], ""))
	message := sprintf("resources.%s.%s must be a positive quantity", [level, resource])
}

positive_quantity(value) if {
	quantity := sprintf("%v", [value])
	regex.match(`^\+?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+|[numkMGTPE]|[KMGTPE]i)?$`, quantity)
	matches := regex.find_n(`^\+?([0-9]+(\.[0-9]*)?|\.[0-9]+)`, quantity, 1)
	regex.match("[1-9]", matches[0])
}

findings contains {"rule": "K8S_IMAGE_SOURCE", "target": item.target, "message": "use an approved repository with a fixed tag or SHA-256 digest"} if {
	some item in containers
	not approved_image(item.container)
}

approved_image(container) if {
	container.image == "idea-finder:local"
}

approved_image(container) if {
	regex.match(`^(docker\.io/)?grafana/(alloy|loki):v?[0-9]+\.[0-9]+\.[0-9]+@sha256:[a-f0-9]{64}$`, container.image)
}

approved_image(container) if {
	regex.match(`^ghcr\.io/kedacore/(keda|keda-metrics-apiserver|keda-admission-webhooks):[0-9]+\.[0-9]+\.[0-9]+@sha256:[a-f0-9]{64}$`, container.image)
}

approved_image(container) if {
	regex.match(`^docker\.io/library/kong:[0-9]+\.[0-9]+\.[0-9]+@sha256:[a-f0-9]{64}$`, container.image)
}

approved_image(container) if {
	regex.match(`^ghcr\.io/opencost/opencost:[0-9]+\.[0-9]+\.[0-9]+@sha256:[a-f0-9]{64}$`, container.image)
}

approved_image(container) if {
	parts := regex.find_all_string_submatch_n(`^([a-z0-9./_-]+)(?::([A-Za-z0-9_][A-Za-z0-9_.-]{0,127}))?(?:@(sha256:[a-f0-9]{64}))?$`, container.image, 1)
	[_, repository, tag, digest] := parts[0]
	some approved in {
		"ollama/ollama", "prom/prometheus", "grafana/grafana", "library/postgres",
		"apache/kafka", "otel/opentelemetry-collector", "jaegertracing/jaeger",
	}
	repository in {approved, concat("", ["docker.io/", approved]), docker_library_alias(approved)}
	pinned_image(tag, digest)
}

approved_image(container) if {
	regex.match(`^ghcr\.io/opentechil/idea-finder(:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?@sha256:[a-f0-9]{64}$`, container.image)
}

approved_image(container) if {
	regex.match(`^quay\.io/argoproj/argocd:(v[0-9]+\.[0-9]+\.[0-9]+)(@sha256:[a-f0-9]{64})?$`, container.image)
}

docker_library_alias(repository) := trim_prefix(repository, "library/")

pinned_image(_, digest) if {
	digest != ""
}

pinned_image(tag, _) if {
	regex.match(`^v?[0-9]+\.[0-9]+(\.[0-9]+)?([._-][A-Za-z0-9_.-]+)?$`, tag)
}
