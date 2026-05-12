# GitHub PR API Reference

Quick reference for GitHub PR data structures used by this skill.

## Review Comments (Inline Code Comments)

**Endpoint:** `gh api repos/{owner}/{repo}/pulls/{pr}/comments`

| Field | Type | Description |
|-------|------|-------------|
| `id` | integer | Unique comment ID (use for mark_resolved.py) |
| `body` | string | Comment text (markdown) |
| `path` | string | File path the comment is on |
| `line` | integer | Line number in the diff |
| `diff_hunk` | string | Code context around the comment |
| `user.login` | string | Comment author |
| `created_at` | string | ISO timestamp |
| `updated_at` | string | ISO timestamp |
| `html_url` | string | Web URL to the comment |
| `in_reply_to_id` | integer | Parent comment ID (for threaded replies) |

## PR Metadata

**Command:** `gh pr view <number> --json <fields>`

| Field | Description |
|-------|-------------|
| `title` | PR title |
| `body` | PR description |
| `author` | Author object with `login` |
| `state` | OPEN, CLOSED, MERGED |
| `baseRefName` | Target branch |
| `headRefName` | Source branch |
| `url` | Web URL |
| `files` | Array of changed files |
| `comments` | PR conversation comments |
| `reviews` | Review objects |

## Changed Files

From `gh pr view --json files`:

| Field | Description |
|-------|-------------|
| `path` | File path |
| `additions` | Lines added |
| `deletions` | Lines removed |

## Useful Commands

```bash
# Changed file names only
gh pr diff <number> --name-only

# Full diff
gh pr diff <number>

# Update a comment body
gh api repos/{owner}/{repo}/pulls/comments/{id} \
  -X PATCH -f body="new content"
```
