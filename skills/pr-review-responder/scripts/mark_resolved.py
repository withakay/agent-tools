#!/usr/bin/env python3
"""
Mark a PR review comment as resolved by appending the resolution marker and minimizing the comment.

Usage:
    python mark_resolved.py <comment-id> [--comment "optional note"] [--pr <pr-number>]

The script uses the gh CLI which is context-aware of the current repository.
Run this from within the git repository directory.
"""

import argparse
import json
import subprocess
import sys


RESOLUTION_MARKER = "<[resolved]>"
RESOLUTION_NOTE = "> Marked as resolved by OpenCode Code Review Skill"


def run_gh_command(
    args: list[str], input_data: str | None = None
) -> tuple[str, str, int]:
    """Run a gh CLI command and return stdout, stderr, and return code."""
    try:
        result = subprocess.run(
            ["gh"] + args,
            capture_output=True,
            text=True,
            input=input_data,
        )
        return result.stdout, result.stderr, result.returncode
    except FileNotFoundError:
        print(
            "Error: gh CLI not found. Please install it: https://cli.github.com/",
            file=sys.stderr,
        )
        sys.exit(1)


def get_repo_info() -> tuple[str, str]:
    """Get the owner and name of the current repository."""
    stdout, stderr, code = run_gh_command(["repo", "view", "--json", "owner,name"])
    if code != 0:
        print(f"Error getting repo info: {stderr}", file=sys.stderr)
        sys.exit(1)

    repo_info = json.loads(stdout)
    return repo_info["owner"]["login"], repo_info["name"]


def get_comment(owner: str, repo: str, comment_id: str) -> dict:
    """Fetch a review comment by ID."""
    stdout, stderr, code = run_gh_command(
        ["api", f"repos/{owner}/{repo}/pulls/comments/{comment_id}"]
    )
    if code != 0:
        print(f"Error fetching comment {comment_id}: {stderr}", file=sys.stderr)
        sys.exit(1)

    return json.loads(stdout)


def update_comment(owner: str, repo: str, comment_id: str, new_body: str) -> dict:
    """Update a review comment with a new body."""
    stdout, stderr, code = run_gh_command(
        [
            "api",
            f"repos/{owner}/{repo}/pulls/comments/{comment_id}",
            "-X",
            "PATCH",
            "-f",
            f"body={new_body}",
        ]
    )
    if code != 0:
        print(f"Error updating comment {comment_id}: {stderr}", file=sys.stderr)
        sys.exit(1)

    return json.loads(stdout)


def sanitize_comment(optional_comment: str | None) -> str | None:
    """Normalize optional comment text to a single trimmed line."""
    if optional_comment is None:
        return None
    cleaned = " ".join(optional_comment.splitlines()).strip()
    return cleaned or None


def minimize_comment(node_id: str | None, comment_id: str) -> bool:
    """Minimize a review comment via GraphQL (OUTDATED classifier)."""
    if not node_id:
        print(
            f"Warning: could not minimize comment {comment_id} (missing node_id)",
            file=sys.stderr,
        )
        return False

    mutation = (
        "mutation MinimizeComment($subjectId:ID!,$classifier:ReportedContentClassifiers!) "
        "{ minimizeComment(input:{subjectId:$subjectId,classifier:$classifier}) "
        "{ minimizedComment { isMinimized minimizedReason } } }"
    )

    stdout, stderr, code = run_gh_command(
        [
            "api",
            "graphql",
            "-f",
            f"subjectId={node_id}",
            "-f",
            "classifier=OUTDATED",
            "-f",
            f"query={mutation}",
        ]
    )

    if code != 0:
        print(
            f"Warning: failed to minimize comment {comment_id}: {stderr.strip()}",
            file=sys.stderr,
        )
        return False

    try:
        data = json.loads(stdout)
        minimized = (
            data.get("data", {})
            .get("minimizeComment", {})
            .get("minimizedComment", {})
            .get("isMinimized")
        )
        if minimized is True:
            return True
        print(
            f"Warning: minimize returned without confirmation for comment {comment_id}.",
            file=sys.stderr,
        )
        return False
    except json.JSONDecodeError:
        print(
            f"Warning: unexpected response while minimizing comment {comment_id}.",
            file=sys.stderr,
        )
        return False


def mark_resolved(
    comment_id: str, comment: str | None = None, dry_run: bool = False
) -> bool:
    """
    Mark a comment as resolved by appending the resolution marker.

    Returns True if the comment was updated, False if already resolved.
    """
    owner, repo = get_repo_info()
    comment_note = sanitize_comment(comment)

    # Fetch current comment
    comment_data = get_comment(owner, repo, comment_id)
    current_body = comment_data.get("body", "")

    # Check if already resolved
    if RESOLUTION_MARKER in current_body:
        print(f"Comment {comment_id} is already marked as resolved.", file=sys.stderr)
        return False

    # Append resolution marker (with optional comment)
    resolution_lines = [current_body, "", RESOLUTION_MARKER, "", RESOLUTION_NOTE]
    if comment_note:
        resolution_lines.append(f"> {comment_note}")
    new_body = "\n".join(resolution_lines)

    if dry_run:
        print(f"Would update comment {comment_id}:")
        print(
            f"  Original: {current_body[:100]}..."
            if len(current_body) > 100
            else f"  Original: {current_body}"
        )
        print(
            f"  New: {new_body[:100]}..."
            if len(new_body) > 100
            else f"  New: {new_body}"
        )
        print("  Would minimize comment")
        return True

    # Update the comment
    updated = update_comment(owner, repo, comment_id, new_body)
    minimized = minimize_comment(comment_data.get("node_id"), comment_id)

    print(f"Marked comment {comment_id} as resolved.")
    if not minimized:
        print(
            "Minimize step failed; comment remains visible. Minimize manually if needed.",
            file=sys.stderr,
        )
    else:
        print("Comment minimized (hidden).")
    print(f"URL: {updated.get('html_url', updated.get('url', ''))}")
    return True


def unmark_resolved(comment_id: str, dry_run: bool = False) -> bool:
    """
    Remove the resolution marker from a comment.

    Returns True if the marker was removed, False if not present.
    """
    owner, repo = get_repo_info()

    # Fetch current comment
    comment = get_comment(owner, repo, comment_id)
    current_body = comment.get("body", "")

    # Check if resolved
    if RESOLUTION_MARKER not in current_body:
        print(f"Comment {comment_id} is not marked as resolved.", file=sys.stderr)
        return False

    # Remove resolution marker, note, and optional comment
    import re

    # Pattern to match the resolution block (marker + optional note/comment)
    pattern = (
        rf"\n*{re.escape(RESOLUTION_MARKER)}\n*"
        rf"(?:{re.escape(RESOLUTION_NOTE)}\n*)?"
        rf"(?:> .*\n*)?"
    )
    new_body = re.sub(pattern, "", current_body, flags=re.MULTILINE).rstrip()

    if dry_run:
        print(f"Would update comment {comment_id}:")
        print(
            f"  Original: {current_body[:100]}..."
            if len(current_body) > 100
            else f"  Original: {current_body}"
        )
        print(
            f"  New: {new_body[:100]}..."
            if len(new_body) > 100
            else f"  New: {new_body}"
        )
        return True

    # Update the comment
    updated = update_comment(owner, repo, comment_id, new_body)
    print(f"Removed resolved marker from comment {comment_id}.")
    print(f"URL: {updated.get('html_url', updated.get('url', ''))}")
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Mark or unmark a PR review comment as resolved."
    )
    parser.add_argument("comment_id", help="The ID of the review comment to mark")
    parser.add_argument(
        "--unmark",
        action="store_true",
        help="Remove the resolution marker instead of adding it",
    )
    parser.add_argument(
        "--comment",
        help="Optional comment to append when marking resolved",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without making changes",
    )

    args = parser.parse_args()

    if args.unmark:
        success = unmark_resolved(args.comment_id, dry_run=args.dry_run)
    else:
        success = mark_resolved(
            args.comment_id, comment=args.comment, dry_run=args.dry_run
        )

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
