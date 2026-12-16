# 0003. Plugin discovery by Python entry points

Date: 2026-12-16 · Status: accepted

## Context
Goal G6: a new engine is added by writing one plugin package, with no change to the core.

## Decision
Engine plugins implement the `EnginePlugin` protocol (`dbsentinel.plugins.protocols`) and register
under the `dbsentinel.engines` entry point. Channels use `dbsentinel.channels` and anomaly
detectors use `dbsentinel.detectors`. The core never imports a database driver; drivers are
dependencies of their plugin package.

## Consequences
Every plugin must pass the contract suite in `tests/contract/test_engine_plugin.py`.
Installing or removing a plugin is a packaging change, visible in `GET /api/v1/plugins`.
