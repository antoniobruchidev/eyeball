"""Markdown -> a standalone, styled, script-free HTML document.

Raw HTML is disabled explicitly (`{"html": False}` passed as an options
override) rather than relied on as a preset default: the installed
markdown-it-py enables raw HTML passthrough for *both* the "commonmark"
and default presets, since CommonMark's spec treats raw HTML as valid
syntax rather than something to sanitize. We assert the off state via
test rather than assume a preset gives it to us. With it off, a hostile
fragment in a memory file arrives as escaped text. The preview origin's
sandbox and CSP sit above this as belt-and-braces — this module is the
first wall, not the only one.

Wikilinks are resolved by textual pre-processing before the parse; the
known limit is that a literal [[name]] inside a code fence is also
rewritten. Relative-link rewriting happens on the parsed token stream,
which cannot be fooled by code spans.
"""

from __future__ import annotations

import html
import re
from typing import Callable

from markdown_it import MarkdownIt

_WIKILINK = re.compile(r"\[\[([A-Za-z0-9][A-Za-z0-9-]*)\]\]")

MARKDOWN_CSS = """
:root { color-scheme: light dark;
  --fg: #1f2328; --bg: #ffffff; --muted: #59636e;
  --line: #d1d9e0; --code-bg: #f6f8fa; --link: #0969da; }
@media (prefers-color-scheme: dark) {
  :root { --fg: #e6edf3; --bg: #14191f; --muted: #9198a1;
    --line: #30363d; --code-bg: #1c2128; --link: #4493f8; }
}
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 15px/1.6 system-ui, -apple-system, sans-serif; }
main { max-width: 760px; margin: 0 auto; padding: 24px 20px 48px; }
h1, h2, h3 { line-height: 1.25; margin: 1.4em 0 .5em; }
h1 { font-size: 1.6em; border-bottom: 1px solid var(--line);
  padding-bottom: .3em; }
h2 { font-size: 1.3em; }
a { color: var(--link); text-decoration: none; }
a:hover { text-decoration: underline; }
code { background: var(--code-bg); padding: .15em .35em;
  border-radius: 4px; font-size: .92em; }
pre { background: var(--code-bg); padding: 12px 14px; border-radius: 6px;
  overflow-x: auto; }
pre code { background: none; padding: 0; }
blockquote { margin: 0; padding: 0 1em; color: var(--muted);
  border-left: 3px solid var(--line); }
table { border-collapse: collapse; }
th, td { border: 1px solid var(--line); padding: 5px 10px; }
hr { border: none; border-top: 1px solid var(--line); }
"""


def _rewrite_links(tokens, resolve: Callable[[str], str | None]) -> None:
    """Point relative *.md hrefs through the resolver; hide dead ones.

    Hiding link_open/link_close leaves the inner text rendering as plain
    prose — the spec's "degrades to plain text" — without surgery on the
    token list's shape.
    """
    for token in tokens:
        if token.children:
            _rewrite_links(token.children, resolve)
        if token.type != "link_open":
            continue
        href = token.attrGet("href") or ""
        if "://" in href or href.startswith(("/", "#", "mailto:")):
            continue
        if not href.endswith(".md"):
            continue
        target = resolve(href)
        if target is not None:
            token.attrSet("href", target)
        else:
            token.hidden = True
            # The matching close tag is the next link_close among siblings.
            token.meta["_dead"] = True


def _hide_dead_closers(tokens) -> None:
    for token in tokens:
        if token.children:
            _hide_dead_closers(token.children)
    # Walk siblings pairing dead openers with their closers.
    depth_dead: list[bool] = []
    for token in tokens:
        if token.type == "link_open":
            depth_dead.append(bool(token.meta.get("_dead")))
        elif token.type == "link_close" and depth_dead:
            if depth_dead.pop():
                token.hidden = True


def _substitute_wikilinks(text: str, resolve: Callable[[str], str | None]) -> str:
    def replace(match: re.Match) -> str:
        name = match.group(1)
        target = resolve(name)
        if target is not None:
            return f"[{name}]({target})"
        return f"`{name}`"

    return _WIKILINK.sub(replace, text)


def render_page(
    title: str, text: str, resolve: Callable[[str], str | None]
) -> str:
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse(_substitute_wikilinks(text, resolve))
    for token in tokens:
        if token.children:
            _rewrite_links(token.children, resolve)
            _hide_dead_closers(token.children)
    body = md.renderer.render(tokens, md.options, {})
    return (
        "<!doctype html>\n<html>\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{html.escape(title)}</title>\n"
        f"<style>{MARKDOWN_CSS}</style>\n</head>\n"
        f"<body><main class=\"markdown\">\n{body}\n</main></body>\n</html>\n"
    )
