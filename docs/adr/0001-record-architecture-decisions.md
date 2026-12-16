# 0001. Record architecture decisions

Date: 2026-12-16 · Status: accepted

## Context
The project is built spec first. Design choices need a home that sits next to the code and
explains why, so later changes can be weighed against the original reasons.

## Decision
We keep architecture decision records in `docs/adr/`, numbered, one decision per file, in the
format: context, decision, alternatives considered, consequences. A pull request that changes a
decision adds a new ADR that supersedes the old one; old ADRs are never rewritten.

## Consequences
Reviewers can ask "which ADR covers this?" for any structural change.
