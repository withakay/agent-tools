# Page Model

Use this guide when deciding how to shape wiki pages.

## Prefer Page Updates Over Page Proliferation

Before creating a new page, check whether the information belongs in an existing page.

Create a new page only when the subject is durable and likely to be revisited.

Good candidates:

- services
- nodes
- runbooks
- concepts
- durable query artifacts

Poor candidates:

- one-off implementation details with no future reuse
- tiny stubs with no meaningful synthesis
- raw mirrors of source files

## Suggested Frontmatter

Use simple frontmatter when it adds value:

```yaml
---
title: Example Page
type: service
summary: One-line description of what this page is for.
source_type: repo-doc
verification_status: repo-declared
confidence: medium
derived_from:
  - docs/infrastructure.md
last_reviewed: 2026-04-08
---
```

## Verification Labels

Use labels that help the reader interpret confidence:

- `repo-declared`: compiled from repo sources only
- `unverified`: likely time-sensitive or potentially stale
- `live-verified`: only use if the repo explicitly allows live checks

## Drift Notes

When repo content appears time-sensitive, add a short section such as:

## Possible Drift

- This page is derived from repo sources and may not reflect live infrastructure state.
- Verify live state before making operational decisions.

## Index Rules

Every durable page should appear in `index.md` with:

- page title
- relative link
- one-line summary
- page type

## Log Rules

Append entries to `log.md` for:

- setup
- refresh
- ingest
- lint
- query actions that created or substantially updated a durable page
