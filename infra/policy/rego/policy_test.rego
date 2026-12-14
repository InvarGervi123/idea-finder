package main

import rego.v1

test_approved_images if {
	every image in [
		"idea-finder:local",
		"ghcr.io/kedacore/keda:2.18.3@sha256:ca8aacc2041052eb369f97c36399bcd8406431f81f3e77e9ce6051de5ae3e953",
		"grafana/loki:3.6.7@sha256:3c8fd3570dd9219951a60d3f919c7f31923d10baee578b77bc26c4a0b32d092d",
		"grafana/alloy:v1.14.2@sha256:eadfe35ea52b26cbec4d4d780fbcc31edb31108c1c9e537ca59557a5a102c712",
		"docker.io/ollama/ollama:0.40.21",
		"docker.io/library/postgres:17.9-bookworm",
		"ghcr.io/opentechil/idea-finder:1.0.0@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
	] {
		approved_image({"image": image})
	}
}

test_unapproved_images if {
	every image in [
		"attacker/ollama:0.40.21",
		"ghcr.io/kedacore/keda:2.18.3",
		"docker.io.example.com/ollama/ollama:0.40.21",
		"ollama/ollama:latest",
		"grafana/grafana",
		"grafana/loki:3.6.7",
		"grafana/alloy:latest",
		"ghcr.io/opentechil/idea-finder:1.0.0",
		"quay.io/argoproj/argocd-other:v3.2.0",
	] {
		not approved_image({"image": image})
	}
}

test_nested_workload_and_non_root_override if {
	pod := {"kind": "Pod", "metadata": {"name": "nested"}, "spec": {
		"securityContext": {"runAsNonRoot": true, "runAsUser": 10001},
		"initContainers": [{"name": "setup", "securityContext": {"runAsUser": 0}}],
		"ephemeralContainers": [{"name": "debug", "securityContext": {"privileged": true}}],
	}}
	doc := {"kind": "List", "items": [{"kind": "List", "items": [pod]}]}
	results := findings with input as doc
	some result in results
	result.rule == "K8S_NON_ROOT"
	result.target == "k8s/Pod/default/nested/initContainers/setup"
	some debug in results
	debug.rule == "K8S_PRIVILEGED"
	debug.target == "k8s/Pod/default/nested/ephemeralContainers/debug"
}

sample_finding := {"rule": "K8S_RESOURCES", "target": "k8s/Pod/default/example/containers/app", "message": "missing limits"}

sample_exception := {
	"rule": sample_finding.rule,
	"target": sample_finding.target,
	"file": "rendered/default.yaml",
	"owner": "platform",
	"reason": "test exception",
	"expires": "2030-01-01",
}

test_exception_only_waives_matching_finding if {
	other := object.union(sample_finding, {"target": "k8s/Pod/default/other/containers/app"})
	results := deny with findings as {sample_finding, other}
		with source_file as sample_exception.file
		with data.policy_exceptions as [sample_exception]
		with time.now_ns as time.parse_rfc3339_ns("2029-01-01T00:00:00Z")
	results == {"K8S_RESOURCES k8s/Pod/default/other/containers/app: missing limits"}
}

test_exception_wrong_file_does_not_apply if {
	not excepted(sample_finding)
		with source_file as "rendered/minimal.yaml"
		with data.policy_exceptions as [sample_exception]
		with time.now_ns as time.parse_rfc3339_ns("2029-01-01T00:00:00Z")
}

test_exception_expires_at_midnight_utc if {
	results := deny with findings as {sample_finding}
		with source_file as sample_exception.file
		with data.policy_exceptions as [sample_exception]
		with time.now_ns as time.parse_rfc3339_ns("2030-01-01T00:00:00Z")
	count(results) == 2
	"EXCEPTION_INVALID entry 0 is malformed or expired" in results
}

test_exception_requires_owner_and_valid_date if {
	not valid_exception(object.union(sample_exception, {"owner": " "}))
	not valid_exception(object.union(sample_exception, {"expires": "2030-02-30"}))
}

test_source_paths if {
	root := {"root": "/checkout", "rendered": "/tmp/rendered"}
	tf := source_file with data.policy_run as root
		with data.conftest.file as {"dir": "/checkout/infra/terraform", "name": "main.tf"}
	tf == "infra/terraform/main.tf"
	chart := source_file with data.policy_run as root
		with data.conftest.file as {"dir": "/tmp/rendered", "name": "default.yaml"}
	chart == "rendered/default.yaml"
}
