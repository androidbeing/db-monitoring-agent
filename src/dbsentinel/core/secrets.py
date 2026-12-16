"""Secret providers resolve a credential_ref at connect time.

Refs look like "env:ORDERS_DB_DSN" or "aws:dbsentinel/orders-prod". The metadata store keeps
only the ref, never the secret (Security > Secrets, ADR 0008).
"""

from __future__ import annotations

import os
from typing import Protocol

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


class AwsSecretsManagerProvider:
    """Deployed provider: AWS Secrets Manager. Stub until the deployment phase."""

    scheme = "aws"

    def __init__(self, region: str | None = None) -> None:
        self.region = region

    async def resolve(self, ref: str) -> SecretStr:
        # TODO(FR-INV-002, ADR 0008): fetch with boto3 secretsmanager.get_secret_value,
        # cache briefly, never log the value.
        raise NotImplementedError("AWS Secrets Manager provider lands before production")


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
