"""OpenCode-compatible HTML -> Markdown conversion tests (stdlib port)."""

from __future__ import annotations

import pytest

from greatsage.tools import html_markdown
from greatsage.tools.html_markdown import (
    MAX_MARKDOWN_BYTES,
    is_image_attachment_mime,
    is_textual_mime,
)

md = html_markdown.convert_html_to_markdown
text = html_markdown.extract_text_from_html

_CONTENT_BYTES = MAX_MARKDOWN_BYTES - 64 * 1024


def test_extract_text_skips_active_content() -> None:
    html = (
        "<h1>Hello</h1><script>bad()</script><p>world <strong>wide</strong> "
        "<product-name>today</product-name></p><style>.bad {}</style>"
    )
    assert text(html) == "Helloworld wide today"
    assert md(html) == "# Hello\n\nworld **wide** today"


def test_headings_inline_links_images_breaks_hr() -> None:
    html = (
        '<h2>Read <em>this</em></h2><p><a href="https://example.com/a (b)" '
        'title="Example">docs</a><br><img src="diagram.png" alt="a ] b"></p>'
        "<hr><p><del>old</del></p>"
    )
    assert md(html) == (
        '## Read *this*\n\n[docs](https://example.com/a%20\\(b\\) "Example")  '
        "\n![a \\] b](diagram.png)\n\n---\n\n~~old~~"
    )


def test_code_fences_and_entities() -> None:
    html = (
        '<p>Use <code>say(`hello`)</code> now.</p><pre><code '
        'class="language-ts">const fence = ```\n&amp; stays decoded</code></pre>'
    )
    assert md(html) == (
        "Use ``say(`hello`)`` now.\n\n~~~ts\nconst fence = ```\n& stays decoded\n~~~"
    )


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("`x`", "`` `x` ``"),
        ("`x", "`` `x ``"),
        ("x`", "`` x` ``"),
        ("`", "`` ` ``"),
        ("``", "``` `` ```"),
        ("``x`", "``` ``x` ```"),
        ("say(`x`)", "``say(`x`)``"),
        ("a``b`c", "```a``b`c```"),
        ("x", "`x`"),
        (" x ", "`  x  `"),
        (" x", "`  x `"),
        ("x ", "` x  `"),
        ("   ", "`   `"),
        (" ` ", "``  `  ``"),
    ],
)
def test_inline_code_boundaries(content: str, expected: str) -> None:
    assert md(f"<p>Use <code>{content}</code>.</p>") == f"Use {expected}."


@pytest.mark.parametrize(
    ("content", "spare", "expected"),
    [
        ("x`", 7, "``x``"),
        ("😀`", 10, "``😀``"),
        ("x`", 9, "``x``"),
        ("x`", 10, "`` x` ``"),
        ("x`y", 8, "``x``"),
        ("`x", 8, ""),
        ("`x", 9, "`` ` ``"),
        ("`x", 10, "`` `x ``"),
        ("``", 11, "``` ` ```"),
        ("``", 12, "``` `` ```"),
        ("a``b`c", 11, "```a```"),
        ("😀`", 9, ""),
        ("x", 3, ""),
        ("   ", 4, ""),
        ("   ", 5, "` `"),
        (" x", 6, "` `"),
        ("x ", 5, "`x`"),
    ],
)
def test_inline_code_budget_boundaries(content: str, spare: int, expected: str) -> None:
    prefix = "x" * (_CONTENT_BYTES - spare)
    html = f"<p>{prefix}<code>{content}</code></p>"
    output = md(html)
    assert output[: len(prefix)] == prefix
    assert output[len(prefix) :] == expected
    assert len(output.encode("utf-8")) <= MAX_MARKDOWN_BYTES


def test_nested_lists() -> None:
    html = (
        '<ol start="3"><li>alpha<ul><li>nested <strong>item</strong></li></ul>'
        "</li><li><p>beta first</p><p>beta second</p></li></ol>"
    )
    assert md(html) == (
        "3. alpha\n\n   - nested **item**\n\n4. beta first\n\n   beta second"
    )


def test_blockquotes_and_tables() -> None:
    html = (
        "<blockquote><p>quoted <em>text</em></p><ul><li>point</li></ul></blockquote>"
        "<table><thead><tr><th>Name</th><th>Value</th></tr></thead><tbody>"
        "<tr><td>one</td><td><code>1</code></td></tr></tbody></table>"
    )
    assert md(html) == (
        "> quoted *text*\n\n> - point\n\n| Name | Value |\n| --- | --- |\n"
        "| one | `1` |"
    )


def test_entities_and_prose_whitespace() -> None:
    html = (
        "<p>alpha\n  <span>&amp; beta</span> <unknown>caf&eacute;</unknown>"
        "&nbsp;gamma 😀</p><p>delta</p>"
    )
    assert md(html) == "alpha & beta café\u00a0gamma 😀\n\ndelta"


def test_omits_active_and_fallback_content() -> None:
    html = (
        "<p>before <script><b>bad</b></script><style>bad</style><noscript>bad"
        "</noscript><iframe>bad</iframe><object>bad</object><embed src=\"bad\">"
        '<meta content="bad"><link href="bad"><template>bad</template> after</p>'
    )
    assert md(html) == "before after"


def test_deterministic_for_malformed_and_large_input() -> None:
    html = f"<main><p>{'visible &amp; text ' * 4096}</main></p></unknown>"
    first = md(html)
    assert md(html) == first
    assert first.startswith("visible & text visible & text")
    assert len(first) <= len(html)


def test_default_byte_budget() -> None:
    assert MAX_MARKDOWN_BYTES == 5 * 1024 * 1024
    output = md("x" * MAX_MARKDOWN_BYTES)
    assert len(output) == _CONTENT_BYTES


@pytest.mark.parametrize("character", ["é", "😀"])
def test_utf8_boundaries_at_content_limit(character: str) -> None:
    char_bytes = len(character.encode("utf-8"))
    fitting = "aa" + character * ((_CONTENT_BYTES - 2) // char_bytes)
    assert md(fitting) == fitting
    truncated = md(fitting + character)
    assert truncated == fitting
    assert len(truncated.encode("utf-8")) == len(fitting.encode("utf-8"))


def test_deep_list_quote_code_bounds() -> None:
    lists = (f"{'<ul><li>item' * 2000}{'</li></ul>' * 2000}")
    quotes = f"{'<blockquote><p>item' * 2000}{'</p></blockquote>' * 2000}"
    code = f"<pre>{'` x ' * 4096}</pre>"
    assert len(md(lists)) < len(lists) * 4
    assert len(md(quotes)) < len(quotes) * 4
    assert isinstance(md(code), str)


def test_depth_fallback_keeps_visible_text_only() -> None:
    assert md("<div>" * 20_000 + "safe<script><b>bad</b>&amp;</script><p>tail &amp;</p>") == (
        "safe tail &"
    )
    assert md(f"<object>{'<div>' * 10_001}LEAK{'</div>' * 10_001}</object><p>visible</p>") == (
        "visible"
    )
    assert md(f"<pre>{'<i>' * 10_001}visible{'</i>' * 10_001}</pre><p>after</p>") == (
        "visible after"
    )


def test_escapes_markdown_structures() -> None:
    html = "<p># heading</p><p>1. item</p><p>---</p><p>a | b</p>"
    assert md(html) == "\\# heading\n\n1\\. item\n\n\\---\n\na \\| b"


def test_code_whitespace_and_quoted_multiline_blocks() -> None:
    html = (
        "<blockquote><pre>line  \n\n\nnext</pre><table><tr><td>a|b</td>"
        "<td>c</td></tr></table></blockquote>"
    )
    assert md(html) == (
        "> ```\n> line  \n> \n> \n> next\n> ```\n\n"
        "> | a\\|b | c |\n> | --- | --- |"
    )


def test_nested_blockquotes() -> None:
    html = (
        "<blockquote><p>outer</p><blockquote><p>inner</p></blockquote>"
        "<p>end</p></blockquote>"
    )
    assert md(html) == "> outer\n>\n> > inner\n>\n> end"


def test_visible_whitespace_around_inline_emphasis() -> None:
    assert md("<p>a<strong> b</strong> c a <em>b </em>c</p>") == (
        "a **b** c a *b* c"
    )
    assert md("a<strong> </strong>b a<em> </em>b") == "a b a b"
    assert md("<p>a<strong><span> bold</span></strong>c</p>") == "a **bold** c"


def test_preformatted_captures_formatting_as_code_only() -> None:
    assert md("<pre><b>x</b><i>y</i><del>z</del></pre>") == "```\nxyz\n```"


def test_multiline_table_cells_and_nested_tables() -> None:
    html = (
        "<table><tr><td>x<br>y</td><td><code>a|b</code></td>"
        "<td><p>first</p><p>second</p></td></tr></table>"
    )
    assert md(html) == "| x y | `a\\|b` | first second |\n| --- | --- | --- |"
    nested = (
        "<table><tr><th>Parent</th><th>Sibling</th></tr><tr><td>Before"
        "<table><tr><th>Key</th><th>Value</th></tr><tr><td>A</td><td>1</td>"
        "</tr></table>After</td><td>Tail</td></tr></table>"
    )
    assert md(nested) == (
        "| Parent | Sibling |\n| --- | --- |\n| Before Key Value A 1 After | Tail |"
    )


def test_loose_table_text_and_empty_tables() -> None:
    assert md("<table>before<tr><td>cell</td></tr>after</table>") == (
        "before after\n\n| cell |\n| --- |"
    )
    assert md("<table>alpha</table>") == "alpha"


def test_tilde_fences_and_empty_emphasis() -> None:
    assert md("<p>~~~</p><p><strong></strong>content</p><p>~~~</p>") == (
        "\\~\\~\\~\n\ncontent\n\n\\~\\~\\~"
    )


def test_nul_text_and_multiline_inline_code() -> None:
    assert md("<p>before \x000\x00 after</p><pre>code</pre>") == (
        "before \x000\x00 after\n\n```\ncode\n```"
    )
    assert md("<p><code>first\n\n\nsecond  </code></p>") == (
        "` first\n\n\nsecond   `"
    )


def test_prefix_inline_code_at_blockquote_line() -> None:
    assert md("<blockquote><code>x</code> y</blockquote>") == "> `x` y"


def test_links_nested_in_inline_code() -> None:
    html = (
        '<dl><dt><code>socket = new <a href="#constructor">WebSocket</a>'
        "(url)</code><dd>Creates one.</dl>"
    )
    assert md(html) == (
        "**` socket = new  `[`WebSocket`](#constructor)`(url)`**\n: Creates one."
    )
    assert md('<code><a href="#x">x</a></code> after') == "[`x`](#x) after"
    assert md(
        "<dl><dt><code><var>socket</var> = new <code>"
        '<a href="#constructor">WebSocket</a></code>(<var>url</var>)</code>'
        "<dd>Creates one.</dl>"
    ) == "**` socket = new  `[`WebSocket`](#constructor)`(url)`**\n: Creates one."
    assert md('<code>a<a href="/x">b<a href="/y">c</a>d</a>e</code>') == (
        "`a`[`b`](/x)[`c`](/y)`de`"
    )
    assert md('<code>a<a href="/x">b</code>c') == "`a`[`b`](/x)c"
    assert md('<code>a<a href="/x"><div>b</div>c</a>d</code>') == (
        "`a`[](/x)\n\n`bcd`"
    )


def test_nested_list_continuations_and_numbering() -> None:
    html = (
        '<ol start="0"><li value="4"><p>first</p><p>continued</p><ul><li>'
        "<p>nested</p><p>continued nested</p></li></ul></li><li>next</li></ol>"
    )
    assert md(html) == (
        "4. first\n\n   continued\n\n   - nested\n\n     continued nested\n\n5. next"
    )
    assert md('<ol start="100"><li>outer<ul><li>inner</li></ul></li></ol>') == (
        "100. outer\n\n     - inner"
    )
    assert md('<ol start="0"><li>a</li><li>b</li></ol>') == "0. a\n\n1. b"


def test_links_around_blocks_and_nested_anchors() -> None:
    assert md('<a href="/docs">before<div>block</div>after</a>') == (
        "[before](/docs)\n\nblock\n\n[after](/docs)"
    )
    assert md('<a href="/a">x<a href="/b">y</a>z</a>') == "[x](/a)[y](/b)z"
    html = (
        '<a href="/x">before<blockquote><p>quote</p></blockquote><ul><li>item'
        "</li></ul><pre>code</pre><table><tr><td>cell</td></tr></table>after</a>"
    )
    assert md(html) == (
        "[before](/x)\n\n> quote\n\n- item\n\n```\ncode\n```\n\n"
        "| cell |\n| --- |\n\n[after](/x)"
    )


def test_unicode_in_inline_constructs() -> None:
    payload = "😀" * 16
    assert md(f"<strong>{payload}</strong>") == f"**{payload}**"
    assert md(f'<a href="/docs">{payload}</a>') == f"[{payload}](/docs)"
    assert md(f'<img src="image.png" alt="{payload}">') == f"![{payload}](image.png)"
    assert md(f"<code>{payload}</code>") == f"`{payload}`"


def test_quoted_code_with_long_delimiters() -> None:
    payload = "`" * 32 + "~" * 32 + "x" * 64
    output = md(f"<blockquote><pre>{payload}</pre></blockquote>")
    assert output == f"> {'`' * 33}\n> {payload}\n> {'`' * 33}"


def test_tables_separated_from_adjacent_content() -> None:
    html = (
        "intro<table><tr><td>x</td></tr></table>outro<blockquote>quote<table>"
        "<tr><td>cell</td></tr></table></blockquote><ul><li>item<table>"
        "<tr><td>cell</td></tr></table></li></ul>"
    )
    assert md(html) == (
        "intro\n\n| x |\n| --- |\n\noutro\n\n> quote\n\n> | cell |\n> | --- |\n\n"
        "- item\n\n| cell |\n| --- |"
    )


def test_multiline_quoted_code_closed_before_prose() -> None:
    lines = "x\n" * 16
    quoted = "> x\n" * 16
    html = f"<blockquote><pre>{lines}</pre></blockquote><p>tail</p>"
    assert md(html) == f"> ```\n{quoted}> ```\n\ntail"


def test_captions_and_definition_lists() -> None:
    html = (
        "<table><caption>Cache modes</caption><tr><th>Name</th><th>Meaning</th>"
        "</tr><tr><td>A</td><td>Local</td></tr></table><dl><dt>Cache</dt>"
        "<dd>A local store</dd><dt>Origin</dt><dd>The remote source</dd></dl>"
    )
    assert md(html) == (
        "Cache modes\n\n| Name | Meaning |\n| --- | --- |\n| A | Local |\n\n"
        "**Cache**\n: A local store\n\n**Origin**\n: The remote source"
    )


def test_table_spans_fall_back_to_rows() -> None:
    html = (
        '<table><tr><th colspan="2">Group</th></tr><tr><td>A</td>'
        '<td rowspan="2">Shared</td></tr><tr><td>B</td></tr></table>'
    )
    assert md(html) == "Group\n\nA | Shared\n\nB"


def test_head_hidden_and_details() -> None:
    html = (
        "<head><title>noise</title></head><body><p>visible</p><div hidden>"
        'hidden</div><div aria-hidden="true">aria</div><div aria-hidden="false">'
        "shown</div></body>"
    )
    assert md(html) == "visible\n\nshown"
    details = (
        "<details><summary>Closed</summary><p>secret</p></details>"
        "<details open><summary>Open</summary><p>visible</p></details>"
    )
    assert md(details) == "Closed\n\nOpen\n\nvisible"


def test_pre_br_and_multiline_link_titles() -> None:
    html = (
        "<pre>first<br>second</pre><p><a href=\"/x\" title=\"line one\n  "
        'line two">link</a></p>'
    )
    assert md(html) == '```\nfirst\nsecond\n```\n\n[link](/x "line one line two")'


def test_table_cell_pre_and_code_pipes() -> None:
    html = (
        "<table><tr><td><pre>a|b\nnext</pre></td><td><code>x|y</code></td>"
        "</tr></table>"
    )
    assert md(html) == "| a\\|b next | `x\\|y` |\n| --- | --- |"


def test_mime_helpers() -> None:
    assert is_textual_mime("")
    assert is_textual_mime("text/plain")
    assert is_textual_mime("application/json")
    assert is_textual_mime("application/ld+json")
    assert is_textual_mime("application/xml")
    assert is_textual_mime("application/xhtml+xml")
    assert is_textual_mime("application/javascript")
    assert not is_textual_mime("application/pdf")
    assert not is_textual_mime("image/png")
    assert is_image_attachment_mime("image/png")
    assert is_image_attachment_mime("image/jpeg")
    assert not is_image_attachment_mime("image/svg+xml")
    assert not is_image_attachment_mime("image/vnd.fastbidsheet")
    assert not is_image_attachment_mime("text/html")


def test_text_extraction_skip_nested_active_content() -> None:
    html = (
        "<p>a</p><script><b>bad</b></script><style>x</style><noscript>n</noscript>"
        "<iframe>i</iframe><object>o</object><embed src='e'><p>b</p>"
    )
    assert text(html) == "ab"
    assert text("<p>one<p>two") == "onetwo"
