package main

import rego.v1

mesh_kinds := {
	"security.istio.io/v1": {"PeerAuthentication", "AuthorizationPolicy"},
	"networking.istio.io/v1": {"DestinationRule", "VirtualService"},
}

mesh_resource if {
	input.kind in mesh_kinds[input.apiVersion]
	contains(input.metadata.name, "-mesh")
}

mesh_target := sprintf("istio/%s/%s", [input.kind, input.metadata.name])

findings contains {"rule": "MESH_MTLS", "target": mesh_target, "message": "mesh peers must require strict mTLS on every port"} if {
	mesh_resource
	input.kind == "PeerAuthentication"
	not strict_mesh_peer
}

strict_mesh_peer if {
	input.spec.mtls.mode == "STRICT"
	input.spec.selector.matchLabels["idea-finder.io/mesh"] != ""
	count(object.get(input.spec, "portLevelMtls", {})) == 0
}

findings contains {"rule": "MESH_MTLS", "target": mesh_target, "message": "mesh destinations must originate mTLS"} if {
	mesh_resource
	input.kind == "DestinationRule"
	object.get(input, ["spec", "trafficPolicy", "tls", "mode"], "") != "ISTIO_MUTUAL"
}

findings contains {"rule": "MESH_RETRIES", "target": mesh_target, "message": "mesh routes must bound request time and disable retries"} if {
	mesh_resource
	input.kind == "VirtualService"
	some route in input.spec.http
	not bounded_mesh_route(route)
}

bounded_mesh_route(route) if {
	regex.match("^[1-9][0-9]*s$", route.timeout)
	route.retries.attempts == 0
}

findings contains {"rule": "MESH_AUTHORIZATION", "target": mesh_target, "message": "mesh access must name service accounts, methods, paths and ports"} if {
	mesh_resource
	input.kind == "AuthorizationPolicy"
	some rule in input.spec.rules
	not scoped_mesh_rule(rule)
}

scoped_mesh_rule(rule) if {
	count(rule.from) > 0
	count(rule.to) > 0
	every from in rule.from {
		count(from.source.serviceAccounts) > 0
		every account in from.source.serviceAccounts {
			regex.match("^[a-z0-9.-]+/[a-z0-9.-]+$", account)
		}
	}
	every to in rule.to {
		count(to.operation.ports) > 0
		count(to.operation.methods) > 0
		count(to.operation.paths) > 0
		not "*" in to.operation.methods
		not "*" in to.operation.paths
	}
}
