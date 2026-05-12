# Setup Checklist

Use this checklist when setting up `llm-wiki` in a new repo.

## Goals

- choose a wiki root
- define source roots
- define exclusions
- define the write boundary
- choose a freshness threshold
- scaffold a minimal but useful vault

## Setup Steps

1. Inspect the repo shape before asking questions.
2. Identify likely high-signal areas such as `docs/`, `README.md`, infra roots, and scripts.
3. Identify obvious exclusions such as vendor trees, generated files, binaries, and certificates.
4. Ask 3-5 focused questions.
5. Recommend a wiki root instead of assuming one.
6. Scaffold the selected root.
7. Generate a short `AGENTS.md` snippet for review.
8. Optionally create a minimal first-pass set of pages.

## Question Areas

Cover these topics if they are not obvious from the repo:

- what the wiki should optimize for
- whether repo state or live state is authoritative
- whether the wiki may write outside its own root
- how autonomous the maintenance should feel
- whether queries should be fileable back into the wiki

## Defaults

Prefer these defaults unless the repo clearly calls for something else:

- keep the wiki root inside the repo
- keep the wiki Obsidian-compatible
- use a broad repo sweep with targeted exclusions
- use a hybrid config model: `config.yaml` plus `schema.md`
- keep the first scaffold small
- generate an `AGENTS.md` snippet instead of editing the file automatically
