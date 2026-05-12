#!/usr/bin/env zsh
# run-local-ultrareview — render the repository local ultrareview prompt and run it through Claude CLI without writing GitHub comments.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage:
  .agents/skills/claude-local-ultrareview/scripts/run-local-ultrareview.zsh [--print-prompt] [PR_NUMBER] [OWNER/REPO]

Runs the repo-local Claude ultrareview prompt through `claude -p` and prints the review result to stdout.

Options:
  --print-prompt   Print the rendered prompt and exit without invoking Claude.
  -h, --help       Show this help.
USAGE
}

print_prompt=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --print-prompt)
      print_prompt=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      break
      ;;
    -*)
      print -u2 "Unknown option: $1"
      usage >&2
      exit 2
      ;;
    *)
      break
      ;;
  esac
done

repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"

prompt_file=".claude/prompts/local-ultrareview.md"
if [[ ! -f "$prompt_file" ]]; then
  print -u2 "Missing prompt file: $prompt_file"
  exit 1
fi

pr_number="${1:-}"
github_repository="${2:-}"

if [[ -z "$pr_number" ]]; then
  if ! command -v gh >/dev/null 2>&1; then
    print -u2 "Missing required command: gh"
    exit 1
  fi
  pr_number="$(gh pr view --json number -q .number)"
fi

if [[ -z "$github_repository" ]]; then
  if ! command -v gh >/dev/null 2>&1; then
    print -u2 "Missing required command: gh"
    exit 1
  fi
  github_repository="$(gh repo view --json nameWithOwner -q .nameWithOwner)"
fi

if [[ ! "$pr_number" =~ ^[0-9]+$ ]]; then
  print -u2 "PR number must be numeric: $pr_number"
  exit 2
fi

render_prompt() {
  PR_NUMBER="$pr_number" GITHUB_REPOSITORY="$github_repository" perl -0pe \
    's/\{\{PR_NUMBER\}\}/$ENV{PR_NUMBER}/g; s/\{\{GITHUB_REPOSITORY\}\}/$ENV{GITHUB_REPOSITORY}/g' \
    "$prompt_file"
}

if [[ "$print_prompt" -eq 1 ]]; then
  render_prompt
  exit 0
fi

if ! command -v gh >/dev/null 2>&1; then
  print -u2 "Missing required command: gh"
  exit 1
fi

if ! command -v claude >/dev/null 2>&1; then
  print -u2 "Missing required command: claude"
  exit 1
fi

model="${CLAUDE_LOCAL_ULTRAREVIEW_MODEL:-claude-opus-4-7}"

allowed_tools=(
  "Task"
  "Agent"
  "Read"
  "LS"
  "Glob"
  "Grep"
  "Bash(gh pr view:*)"
  "Bash(gh pr diff:*)"
  "Bash(gh pr list:*)"
  "Bash(gh search:*)"
  "Bash(gh issue view:*)"
  "Bash(gh issue list:*)"
  "Bash(gh api repos/*/pulls/*/comments:*)"
  "Bash(git branch:*)"
  "Bash(git status:*)"
  "Bash(git rev-parse:*)"
  "Bash(git merge-base:*)"
  "Bash(git diff:*)"
  "Bash(git show:*)"
  "Bash(git log:*)"
  "Bash(git blame:*)"
  "Bash(rg:*)"
  "Bash(fd:*)"
)

disallowed_tools=(
  "Bash(gh pr comment:*)"
  "Bash(gh pr review:*)"
  "Bash(gh issue comment:*)"
  "Edit"
  "MultiEdit"
  "Write"
)

render_prompt | claude -p \
  --model "$model" \
  --allowedTools "${(j:,:)allowed_tools}" \
  --disallowedTools "${(j:,:)disallowed_tools}" \
  --append-system-prompt "Run this as a read-only local ultrareview. Return only the final review result on stdout. Do not post, update, or delete GitHub comments or reviews. If you use gh api, use it only for read-only GET requests such as pull request review comment retrieval; never send mutations or write operations." \
  "Execute the local PR review prompt provided on stdin for PR #$pr_number in $github_repository. Wait for all review work to complete, then print only the final review result."
