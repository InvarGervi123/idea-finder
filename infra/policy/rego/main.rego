package main

import rego.v1

deny contains msg if {
	some finding in findings
	not excepted(finding)
	msg := sprintf("%s %s: %s", [finding.rule, finding.target, finding.message])
}

warn contains msg if {
	some finding in findings
	excepted(finding)
	msg := sprintf("EXCEPTION %s %s: %s", [finding.rule, finding.target, finding.message])
}

source_file := trim_prefix(file, concat("", [data.policy_run.root, "/"])) if {
	file := concat("/", [data.conftest.file.dir, data.conftest.file.name])
	startswith(file, concat("", [data.policy_run.root, "/"]))
}

source_file := concat("/", ["rendered", data.conftest.file.name]) if {
	data.conftest.file.dir == data.policy_run.rendered
}

excepted(finding) if {
	some entry in data.policy_exceptions
	entry.rule == finding.rule
	entry.target == finding.target
	entry.file == source_file
	valid_exception(entry)
}

valid_exception(entry) if {
	every key in ["rule", "target", "file", "owner", "reason"] {
		is_string(entry[key])
		trim_space(entry[key]) != ""
	}
	regex.match(`^\d{4}-\d{2}-\d{2}$`, entry.expires)
	[year, month, day] := [to_number(part) | some part in split(entry.expires, "-")]
	deadline := time.add_date(0, year - 1970, month - 1, day - 1)
	time.date(deadline) == [year, month, day]
	time.now_ns() < deadline
}

deny contains msg if {
	some index, entry in data.policy_exceptions
	not valid_exception(entry)
	msg := sprintf("EXCEPTION_INVALID entry %d is malformed or expired", [index])
}

deny contains "EXCEPTION_INVALID policy_exceptions must be an array" if {
	not is_array(data.policy_exceptions)
}
