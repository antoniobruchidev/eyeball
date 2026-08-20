from eyeball import mdrender


def _render(text, resolve=lambda target: None):
    return mdrender.render_page("Title", text, resolve)


def test_raw_html_arrives_escaped_never_live():
    # The load-bearing security test: a hostile memory file cannot inject
    # markup, even before the sandbox and CSP weigh in.
    page = _render("hello <script>alert(1)</script> world")
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_markdown_renders_with_structure():
    page = _render("# Head\n\n- item\n\n`code`\n\n"
                   "| a | b |\n|---|---|\n| 1 | 2 |")
    assert "<h1>Head</h1>" in page
    assert "<li>item</li>" in page
    assert "<code>code</code>" in page
    assert "<table>" in page


def test_relative_md_links_rewrite_through_the_resolver():
    page = _render("[One](one.md)",
                   resolve=lambda t: "/doc/abc123" if t == "one.md" else None)
    assert '<a href="/doc/abc123">One</a>' in page


def test_unresolved_md_links_degrade_to_plain_text():
    page = _render("[Gone](gone.md)")
    assert "Gone" in page
    assert 'href="gone.md"' not in page


def test_wikilinks_link_when_the_memory_exists():
    page = _render("see [[one-fact]] here",
                   resolve=lambda t: "/doc/abc" if t == "one-fact" else None)
    assert '<a href="/doc/abc">one-fact</a>' in page


def test_unmatched_wikilinks_render_as_inline_code():
    page = _render("see [[not-yet-written]] here")
    assert "<code>not-yet-written</code>" in page


def test_absolute_urls_pass_through():
    page = _render("[site](https://example.com/x.md)")
    assert 'href="https://example.com/x.md"' in page


def test_page_is_standalone_with_inlined_style():
    page = _render("# x")
    assert page.lstrip().lower().startswith("<!doctype html>")
    assert "<style>" in page
    assert "<title>Title</title>" in page
    assert "prefers-color-scheme: dark" in page
