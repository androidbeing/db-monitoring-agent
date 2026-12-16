# 0008. Secrets from environment variables, then AWS Secrets Manager

Date: 2026-12-16 · Status: accepted

## Context
The agent holds credentials for many databases. The metadata store must never hold a password.

## Decision
Each instance stores a `credential_ref` such as `env:ORDERS_DB_DSN` or `aws:dbsentinel/orders`.
A `SecretProvider` resolves it at connect time. Phase 1 ships the environment-variable provider;
the AWS Secrets Manager provider is added before production deployment. Secrets are never
logged, returned by the API or sent to a language model; a log filter redacts DSNs and passwords as
a second guard (NFR-009).

## Consequences
`.env` files are for local development only and are git-ignored. The repository holds only
`.env.example` with placeholders.
