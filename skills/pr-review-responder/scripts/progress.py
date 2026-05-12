#!/usr/bin/env python3
"""
Check progress on PR review comment resolution.

Usage:
    python progress.py <pr-number-or-url>

Shows: x/y remaining (unresolved/total)
"""

import argparse
import json
import re
import subprocess
import sys


RESOLUTION_MARKER = "<[resolved]>"


def run_gh_command(args: list[str]) -> tuple[str, int]:
    """Run a gh CLI command and return stdout and return code."""
    try:
        result = subprocess.run(
            ["gh"] + args,
            capture_output=True,
            text=True,
        )
        return result.stdout, result.returncode
    except FileNotFoundError:
        print(
            "Error: gh CLI not found. Please install it: https://cli.github.com/",
            file=sys.stderr,
        )
        sys.exit(1)


def extract_pr_number(pr_ref: str) -> str:
    """Extract PR number from a URL or return as-is if already a number."""
    match = re.search(r"/pull/(\d+)", pr_ref)
    if match:
        return match.group(1)
    return pr_ref


def get_repo_info() -> tuple[str, str]:
    """Get the owner and name of the current repository."""
    stdout, code = run_gh_command(["repo", "view", "--json", "owner,name"])
    if code != 0:
        print(f"Error getting repo info: {stdout}", file=sys.stderr)
        sys.exit(1)
    repo_info = json.loads(stdout)
    return repo_info["owner"]["login"], repo_info["name"]


def parse_paginated_json(stdout: str) -> list:
    """Parse potentially paginated JSON output from gh api --paginate."""
    if not stdout.strip():
        return []

    try:
        result = json.loads(stdout)
        return result if isinstance(result, list) else [result]
    except json.JSONDecodeError:
        pass

    # Handle concatenated arrays from pagination: [...][[...]
    try:
        parts = stdout.replace("][", "]\n[").split("\n")
        all_items = []
        for part in parts:
            part = part.strip()
            if part:
                parsed = json.loads(part)
                if isinstance(parsed, list):
                    all_items.extend(parsed)
                else:
                    all_items.append(parsed)
        return all_items
    except json.JSONDecodeError as e:
        print(f"Error parsing paginated JSON: {e}", file=sys.stderr)
        return []


def get_review_comments(owner: str, repo: str, pr_number: str) -> list[dict]:
    """Fetch inline review comments via the API."""
    stdout, code = run_gh_command(
        ["api", f"repos/{owner}/{repo}/pulls/{pr_number}/comments", "--paginate"]
    )
    if code != 0:
        return []
    return parse_paginated_json(stdout)


def get_issue_comments(owner: str, repo: str, pr_number: str) -> list[dict]:
    """Fetch PR issue comments (general conversation comments) via the API."""
    stdout, code = run_gh_command(
        ["api", f"repos/{owner}/{repo}/issues/{pr_number}/comments", "--paginate"]
    )
    if code != 0:
        return []
    return parse_paginated_json(stdout)


def get_pr_metadata(pr_number: str) -> dict:
    """Fetch PR metadata."""
    stdout, code = run_gh_command(
        ["pr", "view", pr_number, "--json", "number,title,url"]
    )
    if code != 0:
        print(f"Error fetching PR: {stdout}", file=sys.stderr)
        sys.exit(1)
    return json.loads(stdout)


def main():
    parser = argparse.ArgumentParser(description="Check PR review progress.")
    parser.add_argument("pr", help="PR number or URL")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Show details of unresolved comments",
    )
    parser.add_argument(
        "--no-issue-comments",
        action="store_true",
        help="Exclude general PR conversation comments (only show inline review comments)",
    )

    args = parser.parse_args()

    pr_number = extract_pr_number(args.pr)
    owner, repo = get_repo_info()

    # Get PR info
    pr_meta = get_pr_metadata(pr_number)

    # Get review comments (inline code comments)
    review_comments = get_review_comments(owner, repo, pr_number)

    # Get issue comments (general PR conversation) by default unless excluded
    issue_comments = []
    if not args.no_issue_comments:
        issue_comments = get_issue_comments(owner, repo, pr_number)

    # Combine all comments
    all_comments = review_comments + issue_comments

    total = len(all_comments)
    resolved = sum(1 for c in all_comments if RESOLUTION_MARKER in c.get("body", ""))
    unresolved = total - resolved

    unresolved_comments = [
        c for c in all_comments if RESOLUTION_MARKER not in c.get("body", "")
    ]

    if args.json:
        output = {
            "pr": pr_meta,
            "total": total,
            "resolved": resolved,
            "unresolved": unresolved,
            "progress": f"{unresolved}/{total} remaining",
            "review_comments": len(review_comments),
            "issue_comments": len(issue_comments),
            "unresolved_comments": [
                {
                    "id": c["id"],
                    "type": "review" if "path" in c else "issue",
                    "path": c.get("path", ""),
                    "line": c.get("line"),
                    "author": c.get("user", {}).get("login", "unknown"),
                    "body": c.get("body", "")[:200],
                    "url": c.get("html_url", ""),
                }
                for c in unresolved_comments
            ],
        }
        print(json.dumps(output, indent=2))
    else:
        print(f"PR #{pr_meta['number']}: {pr_meta['title']}")
        print(f"URL: {pr_meta['url']}")
        print()

        if total == 0:
            print("No comments found.")
            if args.no_issue_comments:
                print(
                    "Tip: Remove --no-issue-comments to also check PR conversation comments"
                )
        else:
            # Progress bar
            bar_width = 30
            filled = int(bar_width * resolved / total) if total > 0 else 0
            bar = "█" * filled + "░" * (bar_width - filled)
            pct = (resolved / total * 100) if total > 0 else 0

            print(f"Progress: [{bar}] {pct:.0f}%")
            print(f"Status: {unresolved}/{total} remaining ({resolved} resolved)")
            if not args.no_issue_comments and (review_comments or issue_comments):
                print(
                    f"  ({len(review_comments)} inline review, {len(issue_comments)} conversation)"
                )

            if args.verbose and unresolved_comments:
                print()
                print("=== Unresolved Comments ===")
                for c in unresolved_comments:
                    comment_type = "review" if "path" in c else "issue"
                    path = c.get("path", "conversation")
                    line = c.get("line", "")
                    location = f"{path}:{line}" if line else path
                    author = c.get("user", {}).get("login", "unknown")
                    body = c.get("body", "")[:100].replace("\n", " ")
                    print(f"\n  [{c['id']}] ({comment_type}) {location} (@{author})")
                    print(f"    {body}{'...' if len(c.get('body', '')) > 100 else ''}")


if __name__ == "__main__":
    main()
