import json
import os
import secrets
import selectors
import socket
import ssl
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from idea_finder.config import secret
from idea_finder.vault import VaultError

POLICIES = Path(__file__).resolve().parents[1] / "infra/vault/policies"


@pytest.mark.parametrize(
    ("address", "mapping", "message"),
    [
        ("http://vault.example", "kv/app#value", "Invalid Vault address"),
        ("https://vault.example", "kv/../app#value", "Invalid Vault KV v2"),
    ],
)
def test_invalid_vault_config_fails_closed(monkeypatch, address, mapping, message):
    monkeypatch.setenv("IDEA_VAULT_ADDR", address)
    monkeypatch.setenv("OPENAI_API_KEY_VAULT", mapping)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-fallback")
    with pytest.raises(VaultError, match=message):
        secret("OPENAI_API_KEY")


def test_existing_file_and_environment_modes(monkeypatch, tmp_path):
    path = tmp_path / "credential"
    path.write_text("  file-value  \n")
    monkeypatch.delenv("OPENAI_API_KEY_VAULT", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY_FILE", str(path))
    monkeypatch.setenv("OPENAI_API_KEY", "env-value")
    assert secret("OPENAI_API_KEY") == "file-value"
    monkeypatch.delenv("OPENAI_API_KEY_FILE")
    assert secret("OPENAI_API_KEY") == "env-value"


class DevVault:
    def __init__(self, address: str, ca: Path, root: str):
        self.address = address
        self.ca = ca
        self.root = root

    def api(self, path: str, data=None, *, token=None, status=200) -> dict[str, Any]:
        request = Request(
            f"{self.address}/v1/{path}",
            json.dumps(data).encode() if data is not None else None,
            {
                "Content-Type": "application/json",
                "X-Vault-Token": self.root if token is None else token,
            },
        )
        try:
            with urlopen(
                request, context=ssl.create_default_context(cafile=self.ca), timeout=3
            ) as r:
                assert r.status == status
                body = r.read()
                return json.loads(body) if body else {}
        except HTTPError as error:
            with error:
                assert error.code == status, f"Unexpected Vault HTTP status {error.code}"
            return {}


@pytest.fixture
def dev_vault(tmp_path) -> Iterator[DevVault]:
    binary = os.getenv("IDEA_TEST_VAULT_BIN")
    if not binary:
        pytest.skip("Set IDEA_TEST_VAULT_BIN to enable the real Vault integration test.")
    with socket.socket() as port:
        port.bind(("127.0.0.1", 0))
        host, number = port.getsockname()
    root = secrets.token_hex(24)
    # Isolate the dev token helper from the operator's Vault CLI configuration.
    environment = {**os.environ, "HOME": str(tmp_path)}
    process = subprocess.Popen(
        [
            binary,
            "server",
            "-dev-tls",
            f"-dev-tls-cert-dir={tmp_path}",
            f"-dev-listen-address={host}:{number}",
            f"-dev-root-token-id={root}",
        ],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        assert process.stdout is not None
        with selectors.DefaultSelector() as ready:
            ready.register(process.stdout, selectors.EVENT_READ)
            output = b""
            while b"Development mode should NOT be used" not in output:
                assert ready.select(8), "Vault dev server startup timed out"
                chunk = os.read(process.stdout.fileno(), 65536)
                assert chunk and len(output) < 65536, "Vault dev server failed to start"
                output += chunk
        yield DevVault(f"https://{host}:{number}", tmp_path / "vault-ca.pem", root)
    finally:
        process.terminate()
        process.communicate(timeout=8)


def test_real_vault_kv_acl_rotation_renewal_and_failure(dev_vault, monkeypatch, tmp_path, caplog):
    vault = dev_vault
    vault.api("sys/mounts/idea-secrets", {"type": "kv", "options": {"version": "2"}}, status=204)
    vault.api("idea-secrets/config", {"cas_required": True, "max_versions": 5}, status=204)
    for policy in POLICIES.glob("*.hcl"):
        vault.api(f"sys/policies/acl/{policy.stem}", {"policy": policy.read_text()}, status=204)

    path = "idea-secrets/data/postgresql"
    writer = vault.api("auth/token/create", {"policies": ["rotate"], "no_default_policy": True})[
        "auth"
    ]["client_token"]
    initial = secrets.token_urlsafe(24)
    rotated = secrets.token_urlsafe(24)
    assert (
        vault.api(path, {"data": {"value": initial}, "options": {"cas": 0}}, token=writer)["data"][
            "version"
        ]
        == 1
    )

    reader = vault.api(
        "auth/token/create-orphan",
        {
            "policies": ["read-postgresql", "renew-self"],
            "no_default_policy": True,
            "period": "15m",
        },
    )["auth"]["client_token"]
    token_file = tmp_path / "reader"
    token_file.write_text(reader)
    monkeypatch.setenv("IDEA_VAULT_ADDR", vault.address)
    monkeypatch.setenv("IDEA_VAULT_CA_FILE", str(vault.ca))
    monkeypatch.setenv("IDEA_VAULT_TOKEN_FILE", str(token_file))
    monkeypatch.setenv("IDEA_FINDER_PG_PASSWORD_VAULT", "idea-secrets/postgresql#value")
    monkeypatch.setenv("IDEA_FINDER_PG_PASSWORD", "synthetic-fallback")
    assert secret("IDEA_FINDER_PG_PASSWORD") == initial
    vault.api(path, {"data": {"value": rotated}, "options": {"cas": 1}}, token=reader, status=403)
    vault.api(path, token=writer, status=403)
    vault.api("idea-secrets/metadata/postgresql", token=reader, status=403)
    version = vault.api("idea-secrets/metadata/postgresql", token=writer)["data"]["current_version"]
    vault.api(path, {"data": {"value": rotated}, "options": {"cas": version}}, token=writer)
    vault.api(
        path, {"data": {"value": initial}, "options": {"cas": version}}, token=writer, status=400
    )
    assert secret("IDEA_FINDER_PG_PASSWORD") == rotated
    assert vault.api("auth/token/renew-self", {}, token=reader)["auth"]["renewable"]

    openai_key = secrets.token_urlsafe(24)
    nyc_token = secrets.token_urlsafe(24)
    vault.api(
        "idea-secrets/data/openai",
        {"data": {"value": openai_key}, "options": {"cas": 0}},
        token=writer,
    )
    vault.api(
        "idea-secrets/data/nyc",
        {"data": {"value": nyc_token}, "options": {"cas": 0}},
        token=writer,
    )
    monkeypatch.setenv("OPENAI_API_KEY_VAULT", "idea-secrets/openai#value")
    monkeypatch.setenv("NYC_OPEN_DATA_APP_TOKEN_VAULT", "idea-secrets/nyc#value")
    with pytest.raises(VaultError, match="HTTP 403"):
        secret("OPENAI_API_KEY")
    provider_token = vault.api(
        "auth/token/create", {"policies": ["read-openai", "read-nyc"], "no_default_policy": True}
    )["auth"]["client_token"]
    replacement = tmp_path / "replacement"
    replacement.write_text(provider_token)
    replacement.replace(token_file)
    assert secret("OPENAI_API_KEY") == openai_key
    assert secret("NYC_OPEN_DATA_APP_TOKEN") == nyc_token
    with pytest.raises(VaultError, match="HTTP 403"):
        secret("IDEA_FINDER_PG_PASSWORD")
    replacement.write_text(reader)
    replacement.replace(token_file)
    monkeypatch.setenv("IDEA_FINDER_PG_PASSWORD_VAULT", "idea-secrets/postgresql#missing")
    with pytest.raises(VaultError, match="field is missing"):
        secret("IDEA_FINDER_PG_PASSWORD")
    monkeypatch.setenv("IDEA_FINDER_PG_PASSWORD_VAULT", "idea-secrets/postgresql#value")
    monkeypatch.delenv("IDEA_VAULT_CA_FILE")
    with pytest.raises(VaultError, match="Vault request failed"):
        secret("IDEA_FINDER_PG_PASSWORD")
    monkeypatch.setenv("IDEA_VAULT_CA_FILE", str(vault.ca))
    vault.api("sys/seal", {}, status=204)
    with pytest.raises(VaultError, match="HTTP 503"):
        secret("IDEA_FINDER_PG_PASSWORD")
    sensitive = (initial, rotated, reader, writer, provider_token, openai_key, nyc_token)
    assert all(value not in caplog.text for value in sensitive)
