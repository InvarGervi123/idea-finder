package main

import rego.v1

test_mesh_rejects_permissive_peer if {
	document := {
		"kind": "PeerAuthentication",
		"apiVersion": "security.istio.io/v1",
		"metadata": {"name": "idea-mesh"},
		"spec": {"mtls": {"mode": "PERMISSIVE"}},
	}
	some finding in findings with input as document
	finding.rule == "MESH_MTLS"
}

test_mesh_rejects_implicit_route_retry if {
	document := {
		"kind": "VirtualService",
		"apiVersion": "networking.istio.io/v1",
		"metadata": {"name": "idea-mesh-app"},
		"spec": {"http": [{"timeout": "5s"}]},
	}
	some finding in findings with input as document
	finding.rule == "MESH_RETRIES"
}

test_mesh_rejects_anonymous_access if {
	document := {
		"kind": "AuthorizationPolicy",
		"apiVersion": "security.istio.io/v1",
		"metadata": {"name": "idea-mesh-app"},
		"spec": {"rules": [{"to": [{"operation": {"paths": ["/"]}}]}]},
	}
	some finding in findings with input as document
	finding.rule == "MESH_AUTHORIZATION"
}
