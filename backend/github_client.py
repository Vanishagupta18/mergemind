import requests, json, os
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv('GITHUB_TOKEN')

# Errors worth retrying — network hiccups and GitHub's own transient failures
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class GitHubTransientError(Exception):
    """Raised for retryable GitHub API failures (rate limits, 5xx, timeouts)."""
    pass


def fetch_diff(repo: str, pr_number: int) -> str:
    """
    Returns the FULL unified diff for a PR.

    Size limits are deliberately NOT applied here: the diff is split per file first
    (diff_parser), and worker.py then caps each file (MAX_DIFF_CHARS_PER_FILE) and the
    number of files (MAX_FILES_PER_PR). Truncating the whole PR up front would silently
    drop every file after the first few.
    """
    url = f'https://api.github.com/repos/{repo}/pulls/{pr_number}'
    headers = {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github.v3.diff'}
    try:
        response = requests.get(url, headers=headers, timeout=15)
    except requests.exceptions.Timeout:
        raise GitHubTransientError(f"Timeout fetching diff for PR #{pr_number}")
    except requests.exceptions.ConnectionError as e:
        raise GitHubTransientError(f"Connection error fetching diff: {e}")

    if response.status_code in RETRYABLE_STATUS_CODES:
        raise GitHubTransientError(f"GitHub returned {response.status_code} fetching diff")
    response.raise_for_status()  # non-retryable errors (e.g. 404, 401) fail loudly, not silently

    return response.text


# ---------------------------------------------------------------------------
# Comment formatting (pure functions, so they can be unit-tested without GitHub)
# ---------------------------------------------------------------------------

# (heading, key in the merged review, always show even when empty?)
COMMENT_SECTIONS = [
    ("🚨 Critical Bugs", "critical_bugs", True),
    ("⚠️ Logic Errors", "logic_errors", False),
    ("🔒 Security Issues", "security_issues", False),
    ("⚡ Performance", "performance_issues", False),
]


def _format_issue(item) -> str:
    """One bullet for an issue dict like {file, line, issue, reasoning, confidence}."""
    if not isinstance(item, dict):
        return f"- {item}"
    where = f"`{item['file']}`" if item.get("file") else ""
    if item.get("line") is not None:
        where += f" (line {item['line']})"
    text = item.get("issue") or "Untitled finding"
    line = f"- {where}: {text}" if where else f"- {text}"
    if item.get("reasoning"):
        line += f" — {item['reasoning']}"
    if item.get("confidence"):
        line += f" _(Confidence: {item['confidence']})_"
    return line


def _format_fix(item) -> str:
    """One bullet for a fix dict like {file, issue, fix}."""
    if not isinstance(item, dict):
        return f"- {item}"
    where = f"`{item['file']}` — " if item.get("file") else ""
    return f"- {where}{item.get('fix') or item.get('issue') or ''}"


def build_comment(review: dict) -> str:
    """Turns a merged review dict into the Markdown comment posted on the PR."""
    parts = [
        "## MergeMind Review",
        f"**Overall Score: {review.get('overall_score', 'N/A')}/10**",
    ]
    files = review.get("files_reviewed") or []
    if files:
        parts.append("Files reviewed: " + ", ".join(f"`{f}`" for f in files))

    for heading, key, always_show in COMMENT_SECTIONS:
        items = review.get(key) or []
        if items:
            parts.append(f"### {heading}\n" + "\n".join(_format_issue(i) for i in items))
        elif always_show:
            parts.append(f"### {heading}\nNo critical bugs found.")

    fixes = review.get("suggested_fixes") or []
    parts.append("### 💡 Suggested Fixes\n" + ("\n".join(_format_fix(f) for f in fixes) if fixes else "None."))
    parts.append("---\n*Reviewed automatically by MergeMind (GPT-4o-mini)*")
    return "\n\n".join(parts)


def post_github_comment(repo: str, pr_number: int, review_json: str) -> str:
    """Posts the review comment. Returns the GitHub comment ID on success."""
    comment = build_comment(json.loads(review_json))

    url = f'https://api.github.com/repos/{repo}/issues/{pr_number}/comments'
    headers = {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github.v3+json'}

    try:
        response = requests.post(url, json={'body': comment}, headers=headers, timeout=15)
    except requests.exceptions.Timeout:
        raise GitHubTransientError(f"Timeout posting comment for PR #{pr_number}")
    except requests.exceptions.ConnectionError as e:
        raise GitHubTransientError(f"Connection error posting comment: {e}")

    if response.status_code in RETRYABLE_STATUS_CODES:
        raise GitHubTransientError(f"GitHub returned {response.status_code} posting comment")
    response.raise_for_status()

    return str(response.json().get("id", ""))
