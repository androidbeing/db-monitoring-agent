# 0005. Auth with self-issued JWTs

Date: 2026-12-16 · Status: accepted

## Context
The API needs sign-in for people (viewer, operator, admin) and tokens for automation. No external
sign-on provider is required for the MVP.

## Decision
The API issues its own JWT bearer tokens: a short-lived access token (default 15 min) and a
refresh token (default 24 h), signed with HS256 using `DBSENTINEL_JWT_SECRET`. Local accounts store
scrypt password hashes. Role checks run in a FastAPI dependency on every route. The Streamlit
dashboard signs in through `POST /api/v1/auth/token` and forwards the access token.

## Consequences
An external sign-on provider can be added later behind the same token checks. The signing secret
comes from the secrets provider once deployed (ADR 0008).
