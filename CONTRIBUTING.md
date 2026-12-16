# Contributing

DB Sentinel is built spec first: the spec changes before the code, in the same pull request.

## Workflow for each change

1. **Specify.** Write or update a feature spec in `specs/features/` with the user story,
   requirement IDs, acceptance criteria and out-of-scope notes.
2. **Decide.** Record any design choice, with the alternatives, as an ADR in `docs/adr/`.
3. **Plan.** Break the feature into tasks in the spec's Tasks section, each linked to an ID.
4. **Test first.** Write failing tests from the acceptance criteria. Name them after the ID
   (`test_fr_col_002_timeout_cancels_probe`) and mark them:
   ```python
   @pytest.mark.fr("FR-COL-002")
   ```
5. **Implement.** Make the tests pass. Keep `specs/api/openapi.yaml` in step
   (`uv run python scripts/export_openapi.py`).
6. **Verify.** CI runs ruff, mypy, pytest with coverage, the OpenAPI check and the
   traceability check.
7. **Close.** Add the tests to the requirement in `specs/traceability.yaml` and set its status to
   `done` once its acceptance criteria pass.

## Requirement IDs

`FR-<AREA>-<NNN>` for functional requirements (INV, COL, HLT, ALR, AGT, UI, API, RPT) and
`NFR-<NNN>` for non-functional ones. IDs are stable: never renumber; retire an ID by marking it.

## Rules that keep the repo public-safe

- No real hostnames, credentials or company data. Use `example.com`, `example.internal` and
  placeholders.
- Never commit `.env`. Credentials are referenced (`env:NAME`, `aws:name`), never stored.
- Probes run read-only queries against catalog and statistics views only.

## Local checks

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest --cov
uv run python scripts/check_traceability.py
uv run python scripts/export_openapi.py --check
```
