#!/usr/bin/env python3
import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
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


def _parse_iso_datetime(value: str) -> datetime:
    value = value.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class PageInfo:
    has_next_page: bool
    end_cursor: Optional[str]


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


REVIEW_THREADS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      number
      url
      title
      updatedAt
      reviewThreads(first: 100, after: $after) {
        nodes {
          id
          isResolved
          isOutdated
          path
          line
          comments(first: 50) {
            nodes {
              id
              databaseId
              url
              body
              createdAt
              updatedAt
              author { login }
            }
          }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
""".strip()

PR_HEAD_COMMIT_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      commits(last: 1) {
        nodes {
          commit {
            oid
            pushedDate
            committedDate
          }
        }
      }
    }
  }
}
""".strip()

COMMIT_DATES_QUERY = """
query($owner: String!, $name: String!, $oid: GitObjectID!) {
  repository(owner: $owner, name: $name) {
    object(oid: $oid) {
      ... on Commit {
        oid
        pushedDate
        committedDate
      }
    }
  }
}
""".strip()


ISSUE_COMMENTS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      comments(first: 100, after: $after) {
        nodes {
          id
          databaseId
          url
          body
          createdAt
          updatedAt
          author { login }
          isMinimized
          minimizedReason
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
""".strip()


PR_REVIEWS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviews(first: 100, after: $after) {
        nodes {
          id
          databaseId
          url
          state
          body
          createdAt
          submittedAt
          updatedAt
          author { login }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
""".strip()


def _read_page_info(page_info: dict[str, Any]) -> PageInfo:
    return PageInfo(
        has_next_page=bool(page_info.get("hasNextPage")),
        end_cursor=page_info.get("endCursor"),
    )


def _get_review_threads(
    owner: str, name: str, pr_number: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    after = None
    pr_info: dict[str, Any] = {}
    threads: list[dict[str, Any]] = []
    while True:
        data = _gh_graphql(
            REVIEW_THREADS_QUERY,
            {"owner": owner, "name": name, "number": pr_number, "after": after},
        )
        pr = data["repository"]["pullRequest"]
        pr_info = {k: pr.get(k) for k in ("number", "url", "title", "updatedAt")}
        page = pr["reviewThreads"]
        threads.extend(page.get("nodes") or [])
        page_info = _read_page_info(page.get("pageInfo") or {})
        if not page_info.has_next_page:
            break
        after = page_info.end_cursor
    return pr_info, threads


def _get_issue_comments(owner: str, name: str, pr_number: int) -> list[dict[str, Any]]:
    after = None
    comments: list[dict[str, Any]] = []
    while True:
        data = _gh_graphql(
            ISSUE_COMMENTS_QUERY,
            {"owner": owner, "name": name, "number": pr_number, "after": after},
        )
        pr = data["repository"]["pullRequest"]
        page = pr["comments"]
        comments.extend(page.get("nodes") or [])
        page_info = _read_page_info(page.get("pageInfo") or {})
        if not page_info.has_next_page:
            break
        after = page_info.end_cursor
    return comments


def _get_pr_reviews(owner: str, name: str, pr_number: int) -> list[dict[str, Any]]:
    after = None
    reviews: list[dict[str, Any]] = []
    while True:
        data = _gh_graphql(
            PR_REVIEWS_QUERY,
            {"owner": owner, "name": name, "number": pr_number, "after": after},
        )
        pr = data["repository"]["pullRequest"]
        page = pr["reviews"]
        reviews.extend(page.get("nodes") or [])
        page_info = _read_page_info(page.get("pageInfo") or {})
        if not page_info.has_next_page:
            break
        after = page_info.end_cursor
    return reviews


def _get_pr_head_commit_dates(
    owner: str, name: str, pr_number: int
) -> tuple[str, Optional[datetime], Optional[datetime]]:
    data = _gh_graphql(
        PR_HEAD_COMMIT_QUERY, {"owner": owner, "name": name, "number": pr_number}
    )
    pr = data["repository"]["pullRequest"]
    nodes = ((pr.get("commits") or {}).get("nodes")) or []
    if not nodes:
        _fatal(f"PR #{pr_number} has no commits.")
    commit = (nodes[0] or {}).get("commit") or {}
    oid = commit.get("oid") or ""
    if not oid:
        _fatal(f"Failed to read PR #{pr_number} head commit oid.")
    pushed_dt = (
        _parse_iso_datetime(commit["pushedDate"]) if commit.get("pushedDate") else None
    )
    committed_dt = (
        _parse_iso_datetime(commit["committedDate"])
        if commit.get("committedDate")
        else None
    )
    return oid, pushed_dt, committed_dt


def _get_commit_dates(
    owner: str, name: str, oid: str
) -> tuple[Optional[datetime], Optional[datetime]]:
    data = _gh_graphql(COMMIT_DATES_QUERY, {"owner": owner, "name": name, "oid": oid})
    obj = (data.get("repository") or {}).get("object") or {}
    pushed_dt = (
        _parse_iso_datetime(obj["pushedDate"]) if obj.get("pushedDate") else None
    )
    committed_dt = (
        _parse_iso_datetime(obj["committedDate"]) if obj.get("committedDate") else None
    )
    return pushed_dt, committed_dt


def _get_local_commit_committer_date(oid: str) -> Optional[datetime]:
    try:
        result = _run(["git", "show", "-s", "--format=%cI", oid])
    except subprocess.CalledProcessError:
        return None
    raw = (result.stdout or "").strip()
    if not raw:
        return None
    return _parse_iso_datetime(raw)


def _resolve_since_dt(
    *,
    owner: str,
    name: str,
    pr_number: int,
    since: Optional[str],
    since_sha: Optional[str],
    since_pr_head: bool,
) -> Optional[datetime]:
    provided = [bool(since), bool(since_sha), bool(since_pr_head)]
    if sum(provided) > 1:
        _fatal("Only one of --since, --since-sha, or --since-pr-head may be provided.")

    if since:
        return _parse_iso_datetime(since)

    if since_pr_head:
        _oid, pushed_dt, committed_dt = _get_pr_head_commit_dates(
            owner, name, pr_number
        )
        resolved = pushed_dt or committed_dt
        if resolved is None:
            _fatal(f"Failed to resolve a timestamp for PR #{pr_number} head commit.")
        return resolved

    if since_sha:
        pushed_dt, committed_dt = _get_commit_dates(owner, name, since_sha)
        resolved = (
            pushed_dt or committed_dt or _get_local_commit_committer_date(since_sha)
        )
        if resolved is None:
            _fatal(f"Failed to resolve a timestamp for commit: {since_sha}")
        return resolved

    return None


def _filter_thread_comments(
    thread: dict[str, Any],
    *,
    since_dt: Optional[datetime],
    exclude_authors: set[str],
) -> list[dict[str, Any]]:
    comments = ((thread.get("comments") or {}).get("nodes")) or []
    filtered: list[dict[str, Any]] = []
    for comment in comments:
        author = (comment.get("author") or {}).get("login") or ""
        if author and author in exclude_authors:
            continue
        updated_at = comment.get("updatedAt") or comment.get("createdAt")
        if not updated_at:
            continue
        updated_dt = _parse_iso_datetime(updated_at)
        if since_dt and updated_dt <= since_dt:
            continue
        filtered.append(comment)
    return filtered


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fetch GitHub PR feedback (review threads + review bodies + PR comments) via gh CLI."
    )
    parser.add_argument("--pr", type=int, required=True, help="Pull request number")
    parser.add_argument(
        "--repo",
        type=str,
        help="Repo in OWNER/NAME form (defaults to git remote origin)",
    )
    parser.add_argument(
        "--since",
        type=str,
        help="Only include items with activity after this ISO time (e.g. 2026-01-16T10:00:00Z)",
    )
    parser.add_argument(
        "--since-sha",
        type=str,
        help="Only include items with activity after the push-time of this commit (falls back to committed date).",
    )
    parser.add_argument(
        "--since-pr-head",
        action="store_true",
        help="Only include items with activity after the PR head commit push-time (i.e. since last push).",
    )
    parser.add_argument(
        "--unresolved-only",
        action="store_true",
        help="Only include unresolved review threads (issue comments are always included if they match --since)",
    )
    parser.add_argument(
        "--exclude-resolved",
        action="store_true",
        help="Exclude resolved review threads.",
    )
    parser.add_argument(
        "--exclude-outdated",
        action="store_true",
        help="Exclude outdated review threads.",
    )
    parser.add_argument(
        "--exclude-minimized",
        action="store_true",
        help="Exclude minimized PR conversation comments.",
    )
    parser.add_argument(
        "--actionable-only",
        action="store_true",
        help="Shorthand for --exclude-resolved --exclude-outdated --exclude-minimized.",
    )
    parser.add_argument(
        "--exclude-author",
        action="append",
        default=[],
        help="Exclude items authored by this login (repeatable).",
    )
    parser.add_argument(
        "--output",
        type=str,
        help="Write full JSON payload to this file path (avoids CLI truncation).",
    )
    parser.add_argument("--json", action="store_true", help="Output JSON only")
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress non-JSON stdout output (implies --output).",
    )
    args = parser.parse_args()

    if args.repo:
        if "/" not in args.repo:
            _fatal("--repo must be OWNER/NAME")
        owner, name = args.repo.split("/", 1)
    else:
        owner, name = _infer_repo()

    if args.actionable_only:
        args.exclude_resolved = True
        args.exclude_outdated = True
        args.exclude_minimized = True

    since_dt = _resolve_since_dt(
        owner=owner,
        name=name,
        pr_number=args.pr,
        since=args.since,
        since_sha=args.since_sha,
        since_pr_head=args.since_pr_head,
    )
    exclude_authors = {
        a.strip() for a in (args.exclude_author or []) if a and a.strip()
    }

    pr_info, review_threads = _get_review_threads(owner, name, args.pr)
    issue_comments = _get_issue_comments(owner, name, args.pr)
    pr_reviews = _get_pr_reviews(owner, name, args.pr)

    filtered_threads: list[dict[str, Any]] = []
    for thread in review_threads:
        if (args.unresolved_only or args.exclude_resolved) and thread.get(
            "isResolved"
        ) is True:
            continue
        if args.exclude_outdated and thread.get("isOutdated") is True:
            continue
        filtered_comments = _filter_thread_comments(
            thread, since_dt=since_dt, exclude_authors=exclude_authors
        )
        if (since_dt or exclude_authors) and not filtered_comments:
            continue
        if since_dt or exclude_authors:
            thread_copy = dict(thread)
            thread_copy["comments"] = {"nodes": filtered_comments}
            filtered_threads.append(thread_copy)
        else:
            filtered_threads.append(thread)

    filtered_issue_comments: list[dict[str, Any]] = []
    for comment in issue_comments:
        if args.exclude_minimized and comment.get("isMinimized") is True:
            continue
        author = (comment.get("author") or {}).get("login") or ""
        if author and author in exclude_authors:
            continue
        updated_at = comment.get("updatedAt") or comment.get("createdAt")
        if not updated_at:
            continue
        updated_dt = _parse_iso_datetime(updated_at)
        if since_dt and updated_dt <= since_dt:
            continue
        filtered_issue_comments.append(comment)

    filtered_pr_reviews: list[dict[str, Any]] = []
    for review in pr_reviews:
        author = (review.get("author") or {}).get("login") or ""
        if author and author in exclude_authors:
            continue
        updated_at = (
            review.get("updatedAt")
            or review.get("submittedAt")
            or review.get("createdAt")
        )
        if not updated_at:
            continue
        updated_dt = _parse_iso_datetime(updated_at)
        if since_dt and updated_dt <= since_dt:
            continue
        filtered_pr_reviews.append(review)

    payload = {
        "repo": {"owner": owner, "name": name},
        "pullRequest": pr_info,
        "fetchedAt": _format_iso(datetime.now(timezone.utc)),
        "since": _format_iso(since_dt) if since_dt else None,
        "reviewThreads": filtered_threads,
        "reviews": filtered_pr_reviews,
        "issueComments": filtered_issue_comments,
    }

    if args.quiet and not args.output:
        _fatal("--quiet requires --output.")

    if args.output:
        output_path = Path(args.output).expanduser()
        if output_path.parent:
            output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        if args.quiet:
            return 0
        print(f"Wrote JSON to: {output_path}")
        print(f"Review threads: {len(filtered_threads)}")
        print(f"Review bodies: {len(filtered_pr_reviews)}")
        print(f"PR conversation comments: {len(filtered_issue_comments)}")
        return 0

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"Repo: {owner}/{name}")
    if pr_info:
        print(f"PR: #{pr_info.get('number')} {pr_info.get('title')}")
        print(f"URL: {pr_info.get('url')}")
        if pr_info.get("updatedAt"):
            print(f"PR updatedAt: {pr_info.get('updatedAt')}")
    if since_dt:
        print(f"Filtered since: {_format_iso(since_dt)}")
    print()

    print(f"Review threads: {len(filtered_threads)}")
    for thread in filtered_threads:
        thread_id = thread.get("id", "") or ""
        path = thread.get("path") or ""
        line = thread.get("line")
        resolved = "resolved" if thread.get("isResolved") else "open"
        outdated = "outdated" if thread.get("isOutdated") else "current"
        suffix = f"{path}:{line}" if (path and line) else path
        print(f"- {resolved}/{outdated} {suffix} threadId={thread_id}")
    print()

    print(f"Review bodies: {len(filtered_pr_reviews)}")
    for review in filtered_pr_reviews:
        review_id = review.get("id", "") or ""
        author = (review.get("author") or {}).get("login") or "unknown"
        state = review.get("state") or "UNKNOWN"
        submitted = review.get("submittedAt") or review.get("createdAt") or ""
        print(f"- {author} {state} {submitted} reviewId={review_id}")
    print()

    print(f"PR conversation comments: {len(filtered_issue_comments)}")
    for comment in filtered_issue_comments:
        comment_id = comment.get("id", "") or ""
        author = (comment.get("author") or {}).get("login") or "unknown"
        created = comment.get("createdAt") or ""
        minimized = " (minimized)" if comment.get("isMinimized") else ""
        print(f"- {author} {created}{minimized} commentId={comment_id}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
