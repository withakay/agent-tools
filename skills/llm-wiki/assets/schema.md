# Wiki Schema

This wiki is LLM-maintained and exists to synthesize repo sources into a persistent knowledge layer.

## Write Boundary

The agent may write only inside the configured wiki root.

## Page Types

- Overview pages explain a broad area.
- Service pages summarize purpose, deployment location, access, dependencies, and important files.
- Node pages summarize infrastructure roles and notable workloads.
- Runbook pages explain how to operate or troubleshoot a system.
- Concept pages explain recurring architecture or operational patterns.
- Query pages capture durable answers that are worth keeping.

## Verification Language

Use `repo-declared` when a page is synthesized from repo sources only.
Use `unverified` when a claim is likely time-sensitive.
Use `live-verified` only when live checks are explicitly allowed by repo-local config.

## Index And Log

Update `index.md` whenever durable pages are created or renamed.
Append to `log.md` for setup, refresh, ingest, lint, and durable query outputs.
