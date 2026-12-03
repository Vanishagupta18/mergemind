"""
Fast unit tests for the pure parts of MergeMind. No database, Redis, OpenAI or GitHub needed.

Run from the backend/ folder:   pytest
"""
from unittest.mock import MagicMock, patch

import pytest
import requests

import github_client
from diff_parser import parse_diff
from file_filters import should_review_file
from idempotency import hash_batch, hash_diff
from language_prompts import detect_language, get_system_prompt


def make_file_diff(name: str, lines: int = 50) -> str:
    body = "".join(f"+line_{i} = {i}\n" for i in range(lines))
    return f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -0,0 +1,{lines} @@\n{body}"


def fake_response(status=200, text="", json_data=None):
    resp = MagicMock()
    resp.status_code = status
    resp.text = text
    resp.json.return_value = json_data or {}
    if status >= 400:
        resp.raise_for_status.side_effect = requests.exceptions.HTTPError(str(status))
    return resp


# ---------------------------------------------------------------- diff_parser
def test_parse_diff_splits_files_in_order():
    full = make_file_diff("a.py") + make_file_diff("b.js") + make_file_diff("c.ts")
    files = parse_diff(full)
    assert [f["filename"] for f in files] == ["a.py", "b.js", "c.ts"]
    assert all(f["diff_text"].startswith("diff --git") for f in files)


def test_parse_diff_empty_input_returns_no_files():
    assert parse_diff("") == []


def test_parse_diff_keeps_each_files_own_changes():
    files = parse_diff(make_file_diff("a.py", 3) + make_file_diff("b.py", 3))
    assert "a.py" in files[0]["diff_text"] and "b.py" not in files[0]["diff_text"]


# ---------------------------------------------------------------- file_filters
@pytest.mark.parametrize("name", [
    "package-lock.json",
    "frontend/package-lock.json",
    "node_modules/left-pad/index.js",
    "src/vendor/lib.py",
    "static/app.min.js",
    "dist/bundle.js",
    "yarn.lock",
])
def test_generated_or_third_party_files_are_skipped(name):
    ok, reason = should_review_file(name)
    assert ok is False and reason


@pytest.mark.parametrize("name", ["app.py", "src/utils.ts", "README.md", "backend/worker.py"])
def test_normal_source_files_are_reviewed(name):
    assert should_review_file(name) == (True, "")


# ---------------------------------------------------------------- idempotency
def test_hash_diff_is_deterministic_and_content_sensitive():
    assert hash_diff("abc") == hash_diff("abc")
    assert hash_diff("abc") != hash_diff("abd")
    assert len(hash_diff("abc")) == 64


def test_hash_batch_ignores_file_order():
    h1, h2, h3 = hash_diff("1"), hash_diff("2"), hash_diff("3")
    assert hash_batch([h1, h2, h3]) == hash_batch([h3, h1, h2])


def test_hash_batch_changes_when_one_file_changes():
    assert hash_batch([hash_diff("1"), hash_diff("2")]) != hash_batch([hash_diff("1"), hash_diff("2 changed")])


# ---------------------------------------------------------------- language prompts
@pytest.mark.parametrize("filename,expected", [
    ("app.py", "python"), ("x.js", "javascript"), ("x.jsx", "javascript"),
    ("x.ts", "typescript"), ("x.tsx", "typescript"), ("Main.java", "java"),
    ("main.go", "general-purpose"),
])
def test_detect_language(filename, expected):
    assert detect_language(filename) == expected


def test_system_prompt_contains_intent_check_and_language_checklist():
    prompt = get_system_prompt("app.py")
    assert "INTENT CHECK" in prompt
    assert "Mutable default arguments" in prompt


# ---------------------------------------------------------------- github_client.fetch_diff
def test_fetch_diff_returns_the_full_diff_not_a_truncated_one():
    """Regression: the whole PR diff used to be cut to 4000 chars, silently dropping later files."""
    big = "".join(make_file_diff(f"file_{i}.py", 100) for i in range(8))
    assert len(big) > 4000
    with patch.object(github_client.requests, "get", return_value=fake_response(200, big)):
        assert github_client.fetch_diff("o/r", 1) == big
    assert len(parse_diff(big)) == 8


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_fetch_diff_retryable_status_raises_transient_error(status):
    with patch.object(github_client.requests, "get", return_value=fake_response(status)):
        with pytest.raises(github_client.GitHubTransientError):
            github_client.fetch_diff("o/r", 1)


def test_fetch_diff_timeout_is_transient():
    with patch.object(github_client.requests, "get", side_effect=requests.exceptions.Timeout()):
        with pytest.raises(github_client.GitHubTransientError):
            github_client.fetch_diff("o/r", 1)


def test_fetch_diff_404_is_not_retried():
    with patch.object(github_client.requests, "get", return_value=fake_response(404)):
        with pytest.raises(requests.exceptions.HTTPError):
            github_client.fetch_diff("o/r", 1)


# ---------------------------------------------------------------- github_client.build_comment / post
SAMPLE_REVIEW = {
    "overall_score": 7.0,
    "files_reviewed": ["app.py", "page.html"],
    "critical_bugs": [{"file": "app.py", "line": 3, "issue": "divide uses multiplication",
                       "reasoning": "Name says divide, body does a * b", "confidence": "High"}],
    "logic_errors": [],
    "security_issues": [{"file": "page.html", "line": None, "issue": "Unescaped innerHTML", "confidence": "Medium"}],
    "performance_issues": [],
    "suggested_fixes": [{"file": "app.py", "issue": "divide", "fix": "Change return a * b to return a / b"}],
}


def test_build_comment_is_readable_and_not_raw_dicts():
    comment = github_client.build_comment(SAMPLE_REVIEW)
    assert "7.0/10" in comment
    assert "`app.py` (line 3)" in comment
    assert "divide uses multiplication" in comment
    assert "Confidence: High" in comment
    assert "Change return a * b to return a / b" in comment
    assert "{" not in comment  # no raw dict repr leaking into the PR comment


def test_build_comment_includes_security_findings_not_just_critical_bugs():
    assert "Unescaped innerHTML" in github_client.build_comment(SAMPLE_REVIEW)


def test_build_comment_with_no_issues():
    comment = github_client.build_comment({"overall_score": 10, "critical_bugs": [], "suggested_fixes": []})
    assert "No critical bugs found." in comment
    assert "None." in comment
    assert "Logic Errors" not in comment  # empty optional sections are omitted


def test_post_github_comment_returns_comment_id_and_posts_markdown():
    import json
    with patch.object(github_client.requests, "post", return_value=fake_response(201, json_data={"id": 987})) as post:
        comment_id = github_client.post_github_comment("o/r", 5, json.dumps(SAMPLE_REVIEW))
    assert comment_id == "987"
    assert "MergeMind Review" in post.call_args.kwargs["json"]["body"]


def test_post_github_comment_5xx_is_transient():
    import json
    with patch.object(github_client.requests, "post", return_value=fake_response(503)):
        with pytest.raises(github_client.GitHubTransientError):
            github_client.post_github_comment("o/r", 5, json.dumps(SAMPLE_REVIEW))
