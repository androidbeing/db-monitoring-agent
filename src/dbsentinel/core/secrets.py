"""Secret providers resolve a credential_ref at connect time.

Refs look like "env:ORDERS_DB_DSN" or "aws:dbsentinel/orders-prod". The metadata store keeps
only the ref, never the secret (Security > Secrets, ADR 0008).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, Protocol
from urllib.parse import quote

from pydantic import SecretStr


class SecretNotFoundError(LookupError):
    pass


class SecretProvider(Protocol):
    scheme: str

    async def resolve(self, ref: str) -> SecretStr: ...


def split_ref(ref: str) -> tuple[str, str]:
    scheme, sep, name = ref.partition(":")
    if not sep or not name:
        raise ValueError(f"credential_ref must look like 'scheme:name', got {scheme!r}")
    return scheme, name


class EnvSecretProvider:
    """Phase 1 provider: reads the named environment variable."""

    scheme = "env"

    async def resolve(self, ref: str) -> SecretStr:
        scheme, name = split_ref(ref)
        if scheme != self.scheme:
            raise ValueError(f"EnvSecretProvider cannot resolve scheme {scheme!r}")
        value = os.environ.get(name)
        if value is None:
            raise SecretNotFoundError(f"environment variable {name} is not set")
        return SecretStr(value)


def dsn_from_secret(value: str) -> str:
    """A secret holds either a full DSN or the JSON that RDS writes (username, password, host,
    port, dbname). Returns a DSN; the parts are URL-quoted."""
    text = value.strip()
    if not text.startswith("{"):
        return text
    data = json.loads(text)
    engine = str(data.get("engine", "postgresql"))
    scheme = "postgresql" if engine in ("postgres", "postgresql", "aurora-postgresql") else engine
    user = quote(str(data["username"]), safe="")
    password = quote(str(data["password"]), safe="")
    host = str(data["host"])
    port = int(data.get("port", 5432))
    dbname = quote(str(data.get("dbname", "postgres")), safe="")
    return f"{scheme}://{user}:{password}@{host}:{port}/{dbname}"


class AwsSecretsManagerProvider:
    """Deployed provider: AWS Secrets Manager (ADR 0008). Needs the `aws` extra (boto3).

    The ref is "aws:<secret id or ARN>". Values are cached for cache_ttl_s and never logged.
    """

    scheme = "aws"

    def __init__(
        self, region: str | None = None, *, client: Any = None, cache_ttl_s: float = 300.0
    ) -> None:
        self.region = region
        self.cache_ttl_s = cache_ttl_s
        self._client = client
        self._cache: dict[str, tuple[float, SecretStr]] = {}

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("secretsmanager", region_name=self.region)
        return self._client

    async def resolve(self, ref: str) -> SecretStr:
        scheme, name = split_ref(ref)
        if scheme != self.scheme:
            raise ValueError(f"AwsSecretsManagerProvider cannot resolve scheme {scheme!r}")
        cached = self._cache.get(name)
        if cached and time.monotonic() - cached[0] < self.cache_ttl_s:
            return cached[1]
        client = self._get_client()
        try:
            response = await asyncio.to_thread(client.get_secret_value, SecretId=name)
        except Exception as exc:
            # The exception names the secret id only; it never carries the value.
            raise SecretNotFoundError(f"secret {name} could not be read") from exc
        raw = response.get("SecretString")
        if raw is None:
            raise SecretNotFoundError(f"secret {name} has no string value")
        value = SecretStr(dsn_from_secret(raw))
        self._cache[name] = (time.monotonic(), value)
        return value


class SecretResolver:
    """Routes a ref to the provider registered for its scheme."""

    def __init__(self, *providers: SecretProvider) -> None:
        self._providers = {p.scheme: p for p in providers}

    async def resolve(self, ref: str) -> SecretStr:
        scheme, _ = split_ref(ref)
        provider = self._providers.get(scheme)
        if provider is None:
            raise ValueError(f"no secret provider for scheme {scheme!r}")
        return await provider.resolve(ref)


def build_resolver(provider: str, region: str | None = None) -> SecretResolver:
    """env refs always work (dev and tests); aws refs too once the provider is "aws"."""
    if provider == "aws":
        return SecretResolver(EnvSecretProvider(), AwsSecretsManagerProvider(region))
    return SecretResolver(EnvSecretProvider())
