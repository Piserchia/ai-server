"""Static checks on the Desk app's files (build-less ES modules).

The app renders ledger text — card titles, chat messages, commit subjects —
written by agents and read from repositories. It must never put that text
through an HTML parser, load anything from another origin, or describe a
list-equivalent estimate as money spent.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
APP = REPO / "desk_app"
EXPECTED = ["index.html", "styles.css", "app.js", "api.js", "ui.js",
            "views/home.js", "views/project.js", "views/item.js", "views/job.js"]
SVG_NS = "http://www.w3.org/2000/svg"


def _files(*suffixes: str) -> list[Path]:
    return sorted(p for p in APP.rglob("*") if p.is_file() and p.suffix in suffixes)


def test_app_files_exist():
    for rel in EXPECTED:
        assert (APP / rel).is_file(), rel


def test_no_innerhtml_in_app():
    banned = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
              "new Function", "srcdoc", "DOMParser")
    for path in _files(".js", ".html"):
        text = path.read_text()
        for word in banned:
            assert word not in text, f"{path.relative_to(REPO)} uses {word}"


def test_no_inline_script_or_handlers_in_the_shell():
    html = (APP / "index.html").read_text()
    assert not re.search(r"<script(?![^>]*\bsrc=)", html), "inline <script> in index.html"
    assert not re.search(r"\son[a-z]+\s*=", html), "inline event handler in index.html"


def test_no_external_urls():
    for path in _files(".js", ".html", ".css", ".svg"):
        text = path.read_text().replace(SVG_NS, "")
        for line in text.splitlines():
            if line.strip().startswith(("//", "*", "/*")):
                continue
            assert not re.search(r"(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}", line, re.I), (
                f"{path.relative_to(REPO)}: external URL in: {line.strip()[:80]}")


def test_index_references_exist():
    html = (APP / "index.html").read_text()
    refs = re.findall(r'(?:src|href)="([^"]+)"', html)
    assert refs, "index.html references nothing"
    for ref in refs:
        if ref.startswith("#"):
            continue                      # an in-page anchor (the skip link, the wordmark)
        assert ref.startswith("/desk/"), f"{ref} must be an absolute /desk/ path"
        assert (APP / ref[len("/desk/"):]).is_file(), ref


def test_module_imports_resolve():
    for path in _files(".js"):
        for spec in re.findall(r'from\s+"([^"]+)"', path.read_text()):
            assert spec.startswith("."), f"{path.name}: bare import {spec}"
            assert (path.parent / spec).resolve().is_file(), f"{path.name}: {spec}"


def test_every_file_is_a_type_the_server_serves():
    from src.gateway.desk_api import _MEDIA_TYPES
    for path in (p for p in APP.rglob("*") if p.is_file()):
        assert path.suffix in _MEDIA_TYPES, path.relative_to(REPO)
        assert not any(part.startswith(".") for part in path.relative_to(APP).parts)


def test_copy_never_says_spent():
    for path in _files(".js", ".html"):
        text = path.read_text().lower()
        assert "spent" not in text and "billed" not in text, path.relative_to(REPO)
    assert "list-equivalent" in (APP / "views" / "home.js").read_text()
    # the fleet strip shows a dollar figure on every screen: it must say what it is
    assert "this week, list-equivalent" in (APP / "app.js").read_text()


def test_requests_stay_on_the_desk_and_jobs_api():
    """The app talks to /api/desk/* and the existing job-detail endpoint only."""
    for path in _files(".js"):
        for url in re.findall(r'["`](/api/[^"`$]*)', path.read_text()):
            assert url.startswith(("/api/desk/", "/api/jobs/")), f"{path.name}: {url}"


def test_stop_this_request_is_one_call():
    # Cancelling a request closes its approval cards on the server. The app
    # used to dismiss the card itself afterwards, got "already dismissed"
    # back, and showed that error instead of "Request stopped".
    source = (APP / "views" / "cards.js").read_text()
    start = source.index('"Stop this request"')
    handler = source[start:source.index('"Request stopped"', start)]
    assert handler.count("itemAction(") == 1
    assert 'action: "cancel"' in handler and "dismiss" not in handler


def test_approve_says_when_the_manager_is_not_awake():
    # The toast is worked out from the server's answer, not assumed.
    source = (APP / "views" / "cards.js").read_text()
    start = source.index("function approvedWords(")
    words = source[start:source.index("\n}\n", start)]
    assert "woken" in words and "will see it when" in words and "is on it" in words
    start = source.index("function suggestion(")
    block = source[start:source.index("export function suggestionList", start)]
    assert "approvedWords(card, out)" in block          # … and Approve uses them
    ui = (APP / "ui.js").read_text()
    assert 'typeof done === "function"' in ui           # act() can word the toast from the result


def test_a_project_row_shows_how_many_suggestions_wait():
    assert "desk.suggests" in (APP / "views" / "home.js").read_text()


def test_a_desk_with_no_manager_is_not_said_to_wake():
    source = (APP / "views" / "cards.js").read_text()
    start = source.index("function approvedWords(")
    words = source[start:source.index("\n}\n", start)]
    assert "saved for the next manager" in words
