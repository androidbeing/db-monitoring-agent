# Engine plugin template

Copy this folder to `plugins/dbsentinel-<engine>/` and follow the checklist in
[specs/000-product-spec.md](../../specs/000-product-spec.md#adding-an-engine-checklist):

1. Write `specs/engines/<engine>.md` mapping each neutral metric to its source, with gaps listed.
2. Implement `connect`, `check_privileges` and `probes` (see `dbsentinel.plugins.protocols.EnginePlugin`).
3. Register the class under the `dbsentinel.engines` entry point in the plugin's `pyproject.toml`.
4. Pass the plugin contract suite in `tests/contract/test_engine_plugin.py`.
5. Add a recommendation rule pack with at least the engine's top three checks.
6. Document the least-privilege grant script for the engine.

`plugins/dbsentinel-postgresql/` is the worked example.
