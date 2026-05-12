#!/usr/bin/env python3
"""Extract nitpick comments embedded in PR review bodies.

CodeRabbit (and potentially other bots) embed nitpick feedback inside
collapsible <details> blocks in the review body text rather than posting
them as inline review thread comments.  This means gh_pr_feedback.py
returns the raw review bodies but the nitpicks are buried in HTML and
easy to miss.

This script parses review bodies and extracts structured nitpick items
so they can be triaged alongside inline comments.

Currently supported formats:
  - CodeRabbit: 🧹 Nitpick comments (N) sections
  - Generic:    any <details> block whose summary contains "nitpick" (case-insensitive)

Usage:
  # Extract nitpicks from a PR (fetches reviews via gh)
  gh_pr_nitpicks.py --pr 61

  # From a previously-saved feedback JSON file
  gh_pr_nitpicks.py --from-file /tmp/pr-61-feedback.json

  # Filter to a specific bot
  gh_pr_nitpicks.py --pr 61 --author coderabbitai

  # JSON output
  gh_pr_nitpicks.py --pr 61 --json
"""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional


def _run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def _fatal(message: str) -> "NoReturn":
    print(f"[ERROR] {message}", file=sys.stderr)
    raise SystemExit(1)


def _parse_repo_from_git_remote(remote_url: str) -> tuple[str, str]:
    remote_url = remote_url.strip()
    ssh_match = re.match(
        r"^git@github\.com:(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?$", remote_url
    )
    if ssh_match:
        return ssh_match.group("owner"), ssh_match.group("repo")
    https_match = re.match(
        r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$",
        remote_url,
    )
    if https_match:
        return https_match.group("owner"), https_match.group("repo")
    _fatal(f"Unsupported git remote format for GitHub: {remote_url}")


def _infer_repo() -> tuple[str, str]:
    try:
        remote_url = _run(["git", "remote", "get-url", "origin"]).stdout
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or "").strip()
        _fatal(
            f"Failed to read git remote 'origin'. Are you in a git repo? {stderr}".strip()
        )
    return _parse_repo_from_git_remote(remote_url)


def _gh_graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    cmd = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if value is None:
            continue
        cmd += ["-F", f"{key}={value}"]
    try:
        result = _run(cmd)
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or "").strip()
        _fatal(f"gh api graphql failed. Are you authenticated? {stderr}".strip())
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        _fatal(f"Failed to parse gh graphql JSON output: {e}")
    errors = payload.get("errors")
    if errors:
        _fatal(f"GraphQL returned errors: {errors}")
    return payload.get("data", {})


PR_REVIEWS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      number
      url
      title
      reviews(first: 100, after: $after) {
        nodes {
          id
          databaseId
          url
          state
          body
          createdAt
          submittedAt
          author { login }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
""".strip()


def _get_pr_reviews(
    owner: str, name: str, pr_number: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    after = None
    pr_info: dict[str, Any] = {}
    reviews: list[dict[str, Any]] = []
    while True:
        data = _gh_graphql(
            PR_REVIEWS_QUERY,
            {"owner": owner, "name": name, "number": pr_number, "after": after},
        )
        pr = data["repository"]["pullRequest"]
        pr_info = {k: pr.get(k) for k in ("number", "url", "title")}
        page = pr["reviews"]
        reviews.extend(page.get("nodes") or [])
        page_info = page.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        after = page_info.get("endCursor")
    return pr_info, reviews


# ---------------------------------------------------------------------------
# Nitpick extraction
# ---------------------------------------------------------------------------


@dataclass
class NitpickItem:
    file: str
    lines: str  # e.g. "404-424" or "121"
    title: str
    body: str  # full markdown body including any diff suggestions
    diff: Optional[str] = None  # extracted diff block if present


@dataclass
class NitpickSection:
    review_id: str
    review_url: str
    author: str
    submitted_at: str
    count_declared: int  # the (N) from the summary header
    items: list[NitpickItem] = field(default_factory=list)


# Header patterns for finding nitpick sections (the body is extracted by
# _extract_details_body which correctly handles nested <details> tags).
_CODERABBIT_NITPICK_HEADER_RE = re.compile(
    r"<details>\s*\n?\s*<summary>\s*🧹\s*Nitpick comments?\s*\((\d+)\)\s*</summary>",
)

_GENERIC_NITPICK_HEADER_RE = re.compile(
    r"<details>\s*\n?\s*<summary>[^<]*?(?:nitpick|nit\b)[^<]*?</summary>",
    re.IGNORECASE,
)

# Within a nitpick section, match file groupings:
# <details>\n<summary>FILE_PATH (count)</summary><blockquote>...items...</blockquote></details>
_FILE_GROUP_HEADER_RE = re.compile(
    r"<details>\s*\n?\s*<summary>\s*(.+?)\s+\(\d+\)\s*</summary>",
)

# Within a file group, match individual nitpick items:
# `LINE_RANGE`: **Title**\n\nBody...
_ITEM_RE = re.compile(
    r"`(\d+(?:-\d+)?)`:\s*\*\*(.*?)\*\*\s*\n(.*?)(?=\n`\d|$)",
    re.DOTALL,
)

# Extract ```diff blocks
_DIFF_BLOCK_RE = re.compile(
    r"```(?:diff|suggestion)\s*\n(.*?)```",
    re.DOTALL,
)


def _extract_details_body(text: str, start: int) -> Optional[str]:
    """Extract the body of a <details> block starting at *start*, handling nesting.

    *start* should point to the '<' of the opening <details> tag.
    Returns the content between the opening tag's closing '>' (after any
    <blockquote>) and the matching </details>, or None on failure.
    """
    # Skip past the opening <details>...<summary>...</summary> and optional <blockquote>
    header_end = text.find(">", text.find("</summary>", start))
    if header_end == -1:
        return None
    body_start = header_end + 1

    # Skip optional <blockquote> immediately after
    rest = text[body_start:].lstrip()
    if rest.startswith("<blockquote>"):
        bq_offset = text.find("<blockquote>", body_start)
        body_start = bq_offset + len("<blockquote>")

    # Walk forward counting <details> nesting depth to find matching </details>
    depth = 1
    pos = body_start
    open_tag = re.compile(r"<details[\s>]", re.IGNORECASE)
    close_tag = re.compile(r"</details>", re.IGNORECASE)

    while depth > 0 and pos < len(text):
        next_open = open_tag.search(text, pos)
        next_close = close_tag.search(text, pos)

        if next_close is None:
            return None  # unmatched

        if next_open is not None and next_open.start() < next_close.start():
            depth += 1
            pos = next_open.end()
        else:
            depth -= 1
            if depth == 0:
                body_end = next_close.start()
                body = text[body_start:body_end]
                # Strip trailing </blockquote> if present
                body = re.sub(r"\s*</blockquote>\s*$", "", body)
                return body
            pos = next_close.end()

    return None


def _extract_nitpicks_from_body(body: str) -> tuple[int, list[NitpickItem]]:
    """Parse a review body and return (declared_count, items)."""
    items: list[NitpickItem] = []

    # Try CodeRabbit format first
    match = _CODERABBIT_NITPICK_HEADER_RE.search(body)
    if match:
        declared_count = int(match.group(1))
        section_body = _extract_details_body(body, match.start())
    else:
        # Fallback to generic nitpick detection
        match = _GENERIC_NITPICK_HEADER_RE.search(body)
        if not match:
            return 0, []
        declared_count = 0
        section_body = _extract_details_body(body, match.start())

    if not section_body:
        return declared_count, []

    # Try to parse file-grouped items
    for file_header in _FILE_GROUP_HEADER_RE.finditer(section_body):
        file_path = file_header.group(1).strip()
        file_body = _extract_details_body(section_body, file_header.start())
        if not file_body:
            continue

        for item_match in _ITEM_RE.finditer(file_body):
            line_range = item_match.group(1)
            title = item_match.group(2).strip()
            item_body = item_match.group(3).strip()

            diff = None
            diff_match = _DIFF_BLOCK_RE.search(item_body)
            if diff_match:
                diff = diff_match.group(1).strip()

            items.append(
                NitpickItem(
                    file=file_path,
                    lines=line_range,
                    title=title,
                    body=item_body,
                    diff=diff,
                )
            )

    # If file-grouped parsing found nothing, try flat item parsing on the whole section
    if not items:
        for item_match in _ITEM_RE.finditer(section_body):
            line_range = item_match.group(1)
            title = item_match.group(2).strip()
            item_body = item_match.group(3).strip()

            diff = None
            diff_match = _DIFF_BLOCK_RE.search(item_body)
            if diff_match:
                diff = diff_match.group(1).strip()

            items.append(
                NitpickItem(
                    file="(unknown)",
                    lines=line_range,
                    title=title,
                    body=item_body,
                    diff=diff,
                )
            )

    return declared_count, items


def extract_nitpicks(
    reviews: list[dict[str, Any]],
    *,
    authors: Optional[set[str]] = None,
) -> list[NitpickSection]:
    """Extract nitpick sections from a list of review dicts."""
    sections: list[NitpickSection] = []

    for review in reviews:
        body = review.get("body") or ""
        if not body:
            continue

        author = (review.get("author") or {}).get("login") or ""
        if authors and author not in authors:
            continue

        declared_count, items = _extract_nitpicks_from_body(body)
        if declared_count == 0 and not items:
            continue

        sections.append(
            NitpickSection(
                review_id=review.get("id") or "",
                review_url=review.get("url") or "",
                author=author,
                submitted_at=review.get("submittedAt") or review.get("createdAt") or "",
                count_declared=declared_count,
                items=items,
            )
        )

    return sections


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract nitpick comments from PR review bodies (CodeRabbit, etc.)."
    )

    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pr", type=int, help="Pull request number (fetches via gh)")
    source.add_argument(
        "--from-file",
        type=str,
        help="Path to a JSON file from gh_pr_feedback.py (reads the 'reviews' key)",
    )

    parser.add_argument(
        "--repo",
        type=str,
        help="Repo in OWNER/NAME form (defaults to git remote origin). Only used with --pr.",
    )
    parser.add_argument(
        "--author",
        action="append",
        default=[],
        help="Only extract nitpicks from reviews by this author (repeatable). "
        "Common: coderabbitai, gemini-code-assist. Default: all authors.",
    )
    parser.add_argument(
        "--output",
        type=str,
        help="Write JSON output to this file path.",
    )
    parser.add_argument("--json", action="store_true", help="Output JSON to stdout")

    args = parser.parse_args()

    authors: Optional[set[str]] = None
    if args.author:
        authors = {a.strip() for a in args.author if a.strip()}
        if not authors:
            authors = None

    pr_info: dict[str, Any] = {}

    if args.from_file:
        path = Path(args.from_file).expanduser()
        if not path.exists():
            _fatal(f"File not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        reviews = data.get("reviews") or []
        pr_info = data.get("pullRequest") or {}
    else:
        if args.repo:
            if "/" not in args.repo:
                _fatal("--repo must be OWNER/NAME")
            owner, name = args.repo.split("/", 1)
        else:
            owner, name = _infer_repo()
        pr_info, reviews = _get_pr_reviews(owner, name, args.pr)

    sections = extract_nitpicks(reviews, authors=authors)

    total_items = sum(len(s.items) for s in sections)

    payload = {
        "pullRequest": pr_info,
        "nitpickSections": [asdict(s) for s in sections],
        "totalNitpicks": total_items,
    }

    if args.output:
        output_path = Path(args.output).expanduser()
        if output_path.parent:
            output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Wrote JSON to: {output_path}")
        print(f"Nitpick sections: {len(sections)}")
        print(f"Total nitpick items: {total_items}")
        return 0

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    # Human-readable output
    if pr_info:
        pr_num = pr_info.get("number") or ""
        pr_title = pr_info.get("title") or ""
        pr_url = pr_info.get("url") or ""
        if pr_num:
            print(f"PR: #{pr_num} {pr_title}")
        if pr_url:
            print(f"URL: {pr_url}")
        print()

    if not sections:
        print("No nitpick comments found.")
        return 0

    print(f"Found {total_items} nitpick(s) across {len(sections)} review(s):\n")

    for section in sections:
        print(f"── Review by {section.author} ({section.submitted_at})")
        print(
            f"   Declared: {section.count_declared} nitpick(s), parsed: {len(section.items)}"
        )
        if section.review_url:
            print(f"   {section.review_url}")
        print()

        for i, item in enumerate(section.items, 1):
            print(f"   {i}. [{item.file}:{item.lines}] {item.title}")
            # Show first line of body as context
            first_line = item.body.split("\n")[0].strip()
            if first_line and first_line != item.title:
                # Truncate long lines
                if len(first_line) > 120:
                    first_line = first_line[:117] + "..."
                print(f"      {first_line}")
            if item.diff:
                print(f"      (has suggested diff)")
            print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
