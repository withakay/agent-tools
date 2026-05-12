#!/usr/bin/env python3
"""
Fetch PR data including changed files, diffs, and comments.

Usage:
    python fetch_pr.py <pr-number-or-url> [--unresolved-only] [--no-diff]

The script uses the gh CLI which is context-aware of the current repository.
Run this from within the git repository directory.
"""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional


RESOLUTION_MARKER = "<[resolved]>"


@dataclass
class ReviewComment:
    """Represents an inline code review comment."""

    id: int
    author: str
    body: str
    path: str
    line: Optional[int]
    diff_hunk: str
    url: str
    in_reply_to_id: Optional[int]
    is_resolved: bool

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "author": self.author,
            "body": self.body,
            "path": self.path,
            "line": self.line,
            "diff_hunk": self.diff_hunk,
            "url": self.url,
            "in_reply_to_id": self.in_reply_to_id,
            "is_resolved": self.is_resolved,
        }


@dataclass
class PRComment:
    """Represents a PR conversation comment (issue comment)."""

    id: str
    author: str
    body: str
    url: str
    created_at: str
    is_resolved: bool

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "author": self.author,
            "body": self.body,
            "url": self.url,
            "created_at": self.created_at,
            "is_resolved": self.is_resolved,
        }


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
    # Handle GitHub PR URLs
    match = re.search(r"/pull/(\d+)", pr_ref)
    if match:
        return match.group(1)
    # Assume it's already a number
    return pr_ref


def get_pr_metadata(pr_number: str) -> dict:
    """Fetch PR metadata using gh pr view."""
    fields = "number,title,body,author,state,baseRefName,headRefName,files,reviews,comments,url"
    stdout, code = run_gh_command(["pr", "view", pr_number, "--json", fields])
    if code != 0:
        print(f"Error fetching PR metadata: {stdout}", file=sys.stderr)
        sys.exit(1)
    return json.loads(stdout)


def get_pr_diff(pr_number: str) -> str:
    """Fetch the full diff for a PR."""
    stdout, code = run_gh_command(["pr", "diff", pr_number])
    if code != 0:
        print(f"Error fetching PR diff: {stdout}", file=sys.stderr)
        return ""
    return stdout


def get_repo_info() -> tuple[str, str]:
    """Get the owner and name of the current repository."""
    stdout, code = run_gh_command(["repo", "view", "--json", "owner,name"])
    if code != 0:
        print(f"Error getting repo info: {stdout}", file=sys.stderr)
        sys.exit(1)

    repo_info = json.loads(stdout)
    return repo_info["owner"]["login"], repo_info["name"]


def parse_paginated_json(stdout: str) -> list:
    """Parse potentially paginated JSON output from gh api --paginate.

    When --paginate returns multiple pages, gh concatenates JSON arrays
    without a separator, resulting in '][' between pages. We need to handle this.
    """
    if not stdout.strip():
        return []

    # Try direct parse first (single page or empty)
    try:
        result = json.loads(stdout)
        return result if isinstance(result, list) else [result]
    except json.JSONDecodeError:
        pass

    # Handle concatenated arrays from pagination: [...][[...]
    # Split on '][' and parse each array separately
    try:
        # Replace '][' with a unique separator, then split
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


def get_review_threads(pr_number: str, owner: str, name: str) -> dict[int, bool]:
    """Fetch review threads to get actual resolution state.

    Returns a dict mapping comment IDs to their thread's isResolved state.
    """
    # GraphQL query to get review threads with resolution state
    query = """
    query($owner: String!, $name: String!, $pr: Int!, $cursor: String) {
      repository(owner: $owner, name: $name) {
        pullRequest(number: $pr) {
          reviewThreads(first: 100, after: $cursor) {
            pageInfo {
              hasNextPage
              endCursor
            }
            nodes {
              isResolved
              comments(first: 100) {
                nodes {
                  databaseId
                }
              }
            }
          }
        }
      }
    }
    """

    comment_resolved_state: dict[int, bool] = {}
    cursor = None

    while True:
        variables = {"owner": owner, "name": name, "pr": int(pr_number)}
        if cursor:
            variables["cursor"] = cursor

        stdout, code = run_gh_command(
            [
                "api",
                "graphql",
                "-f",
                f"query={query}",
                "-f",
                f"variables={json.dumps(variables)}",
            ]
        )

        if code != 0:
            print(f"Error fetching review threads: {stdout}", file=sys.stderr)
            break

        try:
            data = json.loads(stdout)
            threads_data = (
                data.get("data", {})
                .get("repository", {})
                .get("pullRequest", {})
                .get("reviewThreads", {})
            )

            for thread in threads_data.get("nodes", []):
                is_resolved = thread.get("isResolved", False)
                for comment in thread.get("comments", {}).get("nodes", []):
                    comment_id = comment.get("databaseId")
                    if comment_id:
                        comment_resolved_state[comment_id] = is_resolved

            page_info = threads_data.get("pageInfo", {})
            if page_info.get("hasNextPage"):
                cursor = page_info.get("endCursor")
            else:
                break
        except (json.JSONDecodeError, KeyError) as e:
            print(f"Error parsing review threads: {e}", file=sys.stderr)
            break

    return comment_resolved_state


def get_review_comments(pr_number: str) -> list[ReviewComment]:
    """Fetch inline review comments via the API."""
    owner, name = get_repo_info()

    # Fetch review comments with pagination
    stdout, code = run_gh_command(
        ["api", f"repos/{owner}/{name}/pulls/{pr_number}/comments", "--paginate"]
    )
    if code != 0:
        print(f"Error fetching review comments: {stdout}", file=sys.stderr)
        return []

    comments_data = parse_paginated_json(stdout)

    # Fetch thread resolution state (GitHub's native resolution, not our marker)
    thread_resolved = get_review_threads(pr_number, owner, name)

    comments = []
    for c in comments_data:
        body = c.get("body", "")
        comment_id = c["id"]

        # Check both GitHub's native thread resolution AND our marker
        is_thread_resolved = thread_resolved.get(comment_id, False)
        has_resolution_marker = RESOLUTION_MARKER in body

        comments.append(
            ReviewComment(
                id=comment_id,
                author=c.get("user", {}).get("login", "unknown"),
                body=body,
                path=c.get("path", ""),
                line=c.get("line"),
                diff_hunk=c.get("diff_hunk", ""),
                url=c.get("html_url", c.get("url", "")),
                in_reply_to_id=c.get("in_reply_to_id"),
                is_resolved=is_thread_resolved or has_resolution_marker,
            )
        )

    return comments


def parse_pr_comments(comments_data: list[dict]) -> list[PRComment]:
    """Parse PR conversation comments from gh pr view output."""
    comments = []
    for c in comments_data:
        body = c.get("body", "")
        comments.append(
            PRComment(
                id=c.get("id", ""),
                author=c.get("author", {}).get("login", "unknown"),
                body=body,
                url=c.get("url", ""),
                created_at=c.get("createdAt", ""),
                is_resolved=RESOLUTION_MARKER in body,
            )
        )
    return comments


def format_output(
    metadata: dict,
    review_comments: list[ReviewComment],
    pr_comments: list[PRComment],
    diff: str,
    unresolved_only: bool,
    include_diff: bool,
) -> dict:
    """Format the complete PR data for output."""
    # Filter comments if requested
    if unresolved_only:
        review_comments = [c for c in review_comments if not c.is_resolved]
        pr_comments = [c for c in pr_comments if not c.is_resolved]

    output = {
        "pr": {
            "number": metadata.get("number"),
            "title": metadata.get("title"),
            "body": metadata.get("body"),
            "author": metadata.get("author", {}).get("login"),
            "state": metadata.get("state"),
            "base_branch": metadata.get("baseRefName"),
            "head_branch": metadata.get("headRefName"),
            "url": metadata.get("url"),
        },
        "files": [
            {
                "path": f.get("path"),
                "additions": f.get("additions"),
                "deletions": f.get("deletions"),
            }
            for f in metadata.get("files", [])
        ],
        "review_comments": [c.to_dict() for c in review_comments],
        "pr_comments": [c.to_dict() for c in pr_comments],
        "reviews": [
            {
                "author": r.get("author", {}).get("login"),
                "state": r.get("state"),
                "body": r.get("body"),
            }
            for r in metadata.get("reviews", [])
        ],
        "summary": {
            "total_files": len(metadata.get("files", [])),
            "total_review_comments": len(review_comments),
            "unresolved_review_comments": len(
                [c for c in review_comments if not c.is_resolved]
            ),
            "total_pr_comments": len(pr_comments),
        },
    }

    if include_diff:
        output["diff"] = diff

    return output


def main():
    parser = argparse.ArgumentParser(
        description="Fetch PR data including changed files, diffs, and comments."
    )
    parser.add_argument("pr", help="PR number or URL")
    parser.add_argument(
        "--unresolved-only",
        action="store_true",
        help="Only show comments that are not marked as resolved",
    )
    parser.add_argument(
        "--no-diff", action="store_true", help="Don't include the full diff in output"
    )
    parser.add_argument(
        "--format",
        choices=["json", "text"],
        default="json",
        help="Output format (default: json)",
    )

    args = parser.parse_args()

    pr_number = extract_pr_number(args.pr)

    # Fetch all data
    metadata = get_pr_metadata(pr_number)
    review_comments = get_review_comments(pr_number)
    pr_comments = parse_pr_comments(metadata.get("comments", []))
    diff = "" if args.no_diff else get_pr_diff(pr_number)

    output = format_output(
        metadata=metadata,
        review_comments=review_comments,
        pr_comments=pr_comments,
        diff=diff,
        unresolved_only=args.unresolved_only,
        include_diff=not args.no_diff,
    )

    if args.format == "json":
        print(json.dumps(output, indent=2))
    else:
        # Text format for human reading
        pr = output["pr"]
        print(f"PR #{pr['number']}: {pr['title']}")
        print(f"Author: {pr['author']} | State: {pr['state']}")
        print(f"Branch: {pr['head_branch']} -> {pr['base_branch']}")
        print(f"URL: {pr['url']}")
        print()

        print(f"=== Changed Files ({output['summary']['total_files']}) ===")
        for f in output["files"]:
            print(f"  {f['path']} (+{f['additions']}/-{f['deletions']})")
        print()

        print(
            f"=== Review Comments ({output['summary']['unresolved_review_comments']} unresolved / {output['summary']['total_review_comments']} total) ==="
        )
        for c in output["review_comments"]:
            status = "[RESOLVED]" if c["is_resolved"] else "[UNRESOLVED]"
            print(f"\n{status} {c['author']} on {c['path']}:{c['line']}")
            print(f"  ID: {c['id']}")
            print(
                f"  {c['body'][:200]}..." if len(c["body"]) > 200 else f"  {c['body']}"
            )
        print()

        if output.get("diff"):
            print("=== Diff ===")
            print(output["diff"][:5000])
            if len(output["diff"]) > 5000:
                print(f"... (truncated, {len(output['diff'])} chars total)")


if __name__ == "__main__":
    main()
