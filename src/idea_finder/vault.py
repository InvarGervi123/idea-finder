"""Read explicitly mapped secrets from Vault KV v2."""

import json
import os
import re
import ssl
from http.client import HTTPException
from pathlib import Path
from typing import Any, cast
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

_SEGMENT = r"[A-Za-z0-9_-]+"
_MAX_RESPONSE = 1024 * 1024


class VaultError(ValueError):
    """A safe-to-log Vault configuration or availability failure."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class _Vault:
    def __init__(self) -> None:
        address = os.getenv("IDEA_VAULT_ADDR", "").rstrip("/")
        try:
            url = urlsplit(address)
            secure = url.scheme == "https"
            loopback = url.scheme == "http" and url.hostname in {"127.0.0.1", "::1"}
            if (
                not (secure or loopback)
                or not url.hostname
                or url.username is not None
                or url.path
                or url.query
                or url.fragment
                or url.port == 0
                or any(c.isspace() or ord(c) < 32 for c in address)
            ):
                raise ValueError
            ca_file = os.getenv("IDEA_VAULT_CA_FILE") or None
            context = ssl.create_default_context(cafile=ca_file) if secure else None
        except (OSError, ValueError):
            raise VaultError("Invalid Vault address or CA configuration.") from None
        self.address = address
        self.opener = build_opener(ProxyHandler({}), _NoRedirect(), HTTPSHandler(context=context))

    def request(
        self,
        endpoint: str,
        *,
        token: str | None = None,
        payload: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if token is not None:
            headers["X-Vault-Token"] = token
        if payload is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            self.address + "/v1/" + endpoint,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers=headers,
        )
        try:
            with self.opener.open(request, timeout=3) as response:
                body = response.read(_MAX_RESPONSE + 1)
            if len(body) > _MAX_RESPONSE:
                raise ValueError
            result = json.loads(body)
            if not isinstance(result, dict):
                raise ValueError
            return result
        except HTTPError as error:
            error.close()
            raise VaultError(f"Vault request failed (HTTP {error.code}).") from None
        except (OSError, HTTPException, ValueError):
            raise VaultError("Vault request failed or returned an invalid response.") from None

    def token(self) -> str:
        token_file = os.getenv("IDEA_VAULT_TOKEN_FILE")
        jwt_file = os.getenv("IDEA_VAULT_K8S_JWT_FILE")
        role = os.getenv("IDEA_VAULT_K8S_ROLE")
        if token_file and not (jwt_file or role):
            return _read_credential(token_file)
        if jwt_file and role and not token_file and re.fullmatch(_SEGMENT, role):
            response = self.request(
                "auth/kubernetes/login", payload={"role": role, "jwt": _read_credential(jwt_file)}
            )
            try:
                return _credential(response["auth"]["client_token"])
            except (KeyError, TypeError):
                raise VaultError("Vault login did not return a token.") from None
        raise VaultError("Configure one Vault authentication method.")


def _credential(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", value):
        raise VaultError("Invalid Vault authentication credential.")
    return value


def _read_credential(path: str) -> str:
    try:
        with Path(path).open(encoding="utf-8") as stream:
            value = stream.read(16385)
    except (OSError, UnicodeError, ValueError):
        raise VaultError("Vault authentication file is unreadable.") from None
    if len(value) > 16384:
        raise VaultError("Vault authentication file exceeds the size limit.")
    return _credential(value.strip())


def read_secret(path: str) -> str:
    """Resolve `mount/path#field`; configured keys fail closed."""
    match = re.fullmatch(rf"({_SEGMENT})/({_SEGMENT}(?:/{_SEGMENT})*)#({_SEGMENT})", path)
    if match is None:
        raise VaultError("Invalid Vault KV v2 secret mapping.")
    mount, key, field = match.groups()
    client = _Vault()
    response = client.request(f"{mount}/data/{key}", token=client.token())
    try:
        value = cast(object, response["data"]["data"][field])
    except (KeyError, TypeError):
        raise VaultError("Vault secret field is missing.") from None
    if not isinstance(value, str) or not value.strip():
        raise VaultError("Vault secret field must be a nonempty string.")
    return value
