#!/usr/bin/env python3
import argparse
import json
import subprocess
import sys
from typing import Any


def _run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def _fatal(message: str) -> "NoReturn":
    print(f"[ERROR] {message}", file=sys.stderr)
    raise SystemExit(1)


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
        _fatal(f"gh api graphql failed: {stderr}".strip())

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        _fatal(f"Failed to parse gh graphql JSON output: {e}")

    errors = payload.get("errors")
    if errors:
        _fatal(f"GraphQL returned errors: {errors}")
    return payload.get("data", {})


RESOLVE_THREAD_MUTATION = """
mutation($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) {
    thread { id isResolved }
  }
}
""".strip()


UNRESOLVE_THREAD_MUTATION = """
mutation($threadId: ID!) {
  unresolveReviewThread(input: {threadId: $threadId}) {
    thread { id isResolved }
  }
}
""".strip()


MINIMIZE_COMMENT_MUTATION = """
mutation($subjectId: ID!, $classifier: ReportedContentClassifiers!) {
  minimizeComment(input: {subjectId: $subjectId, classifier: $classifier}) {
    minimizedComment { isMinimized minimizedReason }
  }
}
""".strip()


UNMINIMIZE_COMMENT_MUTATION = """
mutation($subjectId: ID!) {
  unminimizeComment(input: {subjectId: $subjectId}) {
    unminimizedComment { isMinimized minimizedReason }
  }
}
""".strip()


def _cmd_resolve_thread(thread_ids: list[str], *, resolve: bool) -> int:
    mutation = RESOLVE_THREAD_MUTATION if resolve else UNRESOLVE_THREAD_MUTATION
    for thread_id in thread_ids:
        data = _gh_graphql(mutation, {"threadId": thread_id})
        key = "resolveReviewThread" if resolve else "unresolveReviewThread"
        thread = (data.get(key) or {}).get("thread") or {}
        print(json.dumps(thread, indent=2, ensure_ascii=False))
    return 0


def _cmd_minimise_comment(subject_ids: list[str], *, classifier: str) -> int:
    for subject_id in subject_ids:
        data = _gh_graphql(MINIMIZE_COMMENT_MUTATION, {"subjectId": subject_id, "classifier": classifier})
        comment = (data.get("minimizeComment") or {}).get("minimizedComment") or {}
        print(json.dumps(comment, indent=2, ensure_ascii=False))
    return 0


def _cmd_unminimise_comment(subject_ids: list[str]) -> int:
    for subject_id in subject_ids:
        data = _gh_graphql(UNMINIMIZE_COMMENT_MUTATION, {"subjectId": subject_id})
        comment = (data.get("unminimizeComment") or {}).get("unminimizedComment") or {}
        print(json.dumps(comment, indent=2, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Resolve/unresolve PR review threads and minimise/unminimise comments via gh api graphql."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    resolve = subparsers.add_parser("resolve-thread", help="Resolve one or more review threads by node ID")
    resolve.add_argument("thread_ids", nargs="+", help="ReviewThread node IDs")

    unresolve = subparsers.add_parser("unresolve-thread", help="Unresolve one or more review threads by node ID")
    unresolve.add_argument("thread_ids", nargs="+", help="ReviewThread node IDs")

    minimise = subparsers.add_parser("minimize-comment", help="Minimise one or more comments by node ID")
    minimise.add_argument("subject_ids", nargs="+", help="Comment node IDs (IssueComment or PullRequestReviewComment)")
    minimise.add_argument(
        "--classifier",
        required=True,
        help="One of: ABUSE, OFF_TOPIC, OUTDATED, RESOLVED, SPAM, DUPLICATE",
    )

    unminimise = subparsers.add_parser("unminimize-comment", help="Unminimise one or more comments by node ID")
    unminimise.add_argument("subject_ids", nargs="+", help="Comment node IDs")

    args = parser.parse_args()

    if args.command == "resolve-thread":
        return _cmd_resolve_thread(args.thread_ids, resolve=True)
    if args.command == "unresolve-thread":
        return _cmd_resolve_thread(args.thread_ids, resolve=False)
    if args.command == "minimize-comment":
        return _cmd_minimise_comment(args.subject_ids, classifier=args.classifier)
    if args.command == "unminimize-comment":
        return _cmd_unminimise_comment(args.subject_ids)

    _fatal(f"Unknown command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
