"""Unit tests for the main text of a scraped page: saved pages from tests/fixtures/scrape, no network."""
import re
from pathlib import Path

import pytest
from lxml import html as lxml_html
from readability import Document

from app.services import page_content
from app.services.page_content import extract_main_content

FIXTURES = Path(__file__).parent / "fixtures" / "scrape"

# The empty place of the Wikipedia notice in the saved article
EMPTY_SITE_NOTICE = '<div id="siteNotice"><!-- CentralNotice --></div>'

# Text that only the simulated appeal holds
APPEAL_MARK = "simulated donation appeal"


# Lines Readability takes for the text of a short Wikipedia article (VBM-982)
LINES_BESIDE_ARTICLE = ("From Wikipedia, the free encyclopedia", "The content is as wide as possible")

# Saved short Wikipedia articles: file, first sentence, a later line
SHORT_WIKIPEDIA_PAGES = [
    pytest.param("wikipedia_glis.html", "Glis is a genus of rodent", "Only one species, Glis sackdillingensis", id="Glis"),
    pytest.param("wikipedia_graphiurus.html", "The African dormice (genus Graphiurus)", "Woodland dormouse, Graphiurus murinus", id="Graphiurus"),
    pytest.param("wikipedia_eliomys.html", "Eliomys (Ancient Greek", "Maghreb garden dormouse, Eliomys munbyanus", id="Eliomys"),
    pytest.param("wikipedia_dryomys.html", "Dryomys is a genus of dormouse", "Dryomys nitedula", id="Dryomys"),
    pytest.param("wikipedia_desert_dormouse.html", "The desert dormouse (Selevinia betpakdalaensis)", "It hibernates during the coldest months", id="Desert dormouse"),
    pytest.param("wikipedia_ciechanowczyk.html", "Ciechanowczyk", "is a village in the administrative district", id="line of a menu"),
]


def load(name: str) -> str:
    """Reads one saved page."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def plain_readability(html: str) -> str:
    """The main text as it was before the checks: Readability alone."""
    text = lxml_html.fromstring(Document(html).summary()).text_content()
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def article_with_appeal(opening: str, closing: str) -> str:
    """The saved Wikipedia article with the appeal inside the given container."""
    article = load("wikipedia_article.html")
    assert EMPTY_SITE_NOTICE in article
    return article.replace(EMPTY_SITE_NOTICE, f"{opening}{load('wikipedia_appeal.html')}{closing}")


@pytest.fixture
def clean_article_text() -> str:
    """Main text of the saved Wikipedia article without an appeal."""
    text = plain_readability(load("wikipedia_article.html"))
    assert "hazel dormouse" in text.lower()
    return text


@pytest.mark.parametrize("opening, closing", [
    pytest.param('<div id="siteNotice"><div id="centralNotice">', "</div></div>", id="site notice"),
    pytest.param('<div class="fundraising-box">', "</div>", id="named notice block"),
    pytest.param('<div role="dialog">', "</div>", id="dialog"),
    pytest.param('<div id="xyz">', "</div>", id="unknown container, article in main"),
])
def test_appeal_is_replaced_by_the_article(opening, closing, clean_article_text):
    html = article_with_appeal(opening, closing)

    # The fault itself: Readability alone takes the appeal
    assert APPEAL_MARK in plain_readability(html)
    assert extract_main_content(html) == clean_article_text


def test_named_notice_is_found_without_a_marked_main_part(clean_article_text):
    # No <main> and no role: only the removal of notice blocks can help
    html = article_with_appeal('<div class="siteDonationBox">', "</div>")
    html = html.replace("<main", "<div").replace("</main>", "</div>").replace('role="main"', "")

    assert APPEAL_MARK in plain_readability(html)
    assert extract_main_content(html) == clean_article_text


@pytest.mark.parametrize("name", [
    "wikipedia_article.html",
    "news_page.html",
    "blog_page.html",
    "short_article.html",
    "short_article_with_comments.html",
])
def test_right_main_text_is_not_changed(name):
    html = load(name)

    assert extract_main_content(html) == plain_readability(html)


@pytest.mark.parametrize("name, old, new", [
    pytest.param("short_article.html", "", "", id="article element"),
    pytest.param("short_article.html", "article", "div", id="no article element"),
    pytest.param("short_article_with_comments.html", "", "", id="long comment thread"),
])
def test_short_article_keeps_its_text_without_menus(name, old, new):
    html = load(name)
    html = html.replace(f"<{old} ", f"<{new} ").replace(f"</{old}>", f"</{new}>") if old else html

    # The text is short enough to be checked
    tree = page_content._parse(html)
    text = extract_main_content(html)
    share = len(page_content._squash(text)) / len(page_content._visible_text(tree))
    assert share < page_content.MAIN_TEXT_MIN_SHARE

    assert "The town library opens at noon this Friday" in text
    for foreign in ("Section 1:", "Footer link", "Reader 1 writes"):
        assert foreign not in text


def test_comments_named_as_articles_never_replace_a_short_post():
    # The post is in a paywall block, so the notice step removes it; the thread must not win then
    html = load("short_article_with_comments.html").replace('<div class="post">', '<div class="post paywall">')

    assert "The town library opens at noon this Friday" in extract_main_content(html)


def test_comment_thread_marked_as_an_article_never_replaces_a_short_post():
    # The thread is the only part the page marks as an article, so only the comments rule keeps it out
    html = re.sub(r"</?(article|li)\b[^>]*>", "", load("short_article_with_comments.html"))
    html = html.replace('<ol class="comment-list">', '<article class="comment-list">').replace("</ol>", "</article>")

    text = extract_main_content(html)
    assert "The town library opens at noon this Friday" in text
    assert "Reader 1 writes" not in text


@pytest.mark.parametrize("block", ['class="post with-comments"', 'id="comment-policy"'])
def test_short_article_named_like_comments_is_not_replaced_by_a_longer_teaser(block):
    teaser_text = "Another story of this site tells at length how the old bridge was built, and who paid for it. " * 12
    html = load("short_article.html").replace("<article", f"<article {block}", 1)
    html = html.replace("</article>", f'</article><article class="teaser"><span>{teaser_text}</span></article>', 1)

    text = extract_main_content(html)
    assert "The town library opens at noon this Friday" in text
    assert "how the old bridge was built" not in text


def test_nested_comments_are_read_once(monkeypatch):
    # A discussion where every answer lies inside the comment it answers
    depth = 100
    thread = "".join(f'<div class="comment"><p>Reader {i} writes a long answer.</p>' for i in range(depth)) + "</div>" * depth
    html = load("short_article.html").replace("</article>", f"</article>{thread}", 1)
    read = []
    visible_text = page_content._visible_text
    monkeypatch.setattr(page_content, "_visible_text", lambda element: read.append(element) or visible_text(element))

    text = extract_main_content(html)

    assert "The town library opens at noon this Friday" in text
    assert "writes a long answer" not in text
    # Only the outermost comment is read
    assert len([element for element in read if element.get("class") == "comment"]) == 1


def test_page_wrapper_named_after_its_banner_is_not_removed(clean_article_text):
    html = article_with_appeal('<div class="donate-banner">', "</div>")
    html = html.replace('class="mw-page-container"', 'class="mw-page-container has-banner"')

    assert extract_main_content(html) == clean_article_text


def test_failed_check_keeps_the_main_text(monkeypatch):
    html = load("short_article.html")
    expected = plain_readability(html)

    def fail(*_):
        raise ValueError("broken check")

    monkeypatch.setattr(page_content, "_find_better_text", fail)
    assert extract_main_content(html) == expected


@pytest.mark.parametrize("html", ["", "   ", "<html></html>", "<p>open <div><b>broken", "\x00", "<!-- only a comment -->"])
def test_broken_or_empty_html_does_not_raise(html):
    result = extract_main_content(html)

    assert result is None or isinstance(result, str)


def test_xml_declaration_does_not_stop_the_checks(clean_article_text):
    html = '<?xml version="1.0" encoding="utf-8"?>' + article_with_appeal('<div id="siteNotice">', "</div>")

    assert extract_main_content(html) == clean_article_text


@pytest.mark.parametrize("name, first_sentence, later_line", SHORT_WIKIPEDIA_PAGES)
def test_short_wikipedia_article_is_not_replaced_by_a_line_beside_it(name, first_sentence, later_line):
    html = load(name)

    # The fault itself: Readability alone takes a line that lies inside <main>, but beside the article
    assert plain_readability(html).startswith(LINES_BESIDE_ARTICLE)

    text = extract_main_content(html)
    assert first_sentence in text and later_line in text
    # Neither the lines beside the article, nor its menus, facts box and link boxes
    for foreign in (*LINES_BESIDE_ARTICLE, "Main page", "Appearance", "Scientific classification", "Privacy policy", "Wikidata: "):
        assert foreign not in text


@pytest.mark.parametrize("opening, closing", [
    pytest.param('<div id="siteNotice">', "</div>", id="site notice"),
    pytest.param('<div class="fundraising-box">', "</div>", id="named notice block"),
    pytest.param('<div id="xyz">', "</div>", id="unknown container"),
])
@pytest.mark.parametrize("name, first_sentence, later_line", SHORT_WIKIPEDIA_PAGES)
def test_short_wikipedia_article_with_the_appeal_gives_the_same_text(name, first_sentence, later_line, opening, closing):
    html = load(name)
    assert EMPTY_SITE_NOTICE in html
    with_appeal = html.replace(EMPTY_SITE_NOTICE, f"{opening}{load('wikipedia_appeal.html')}{closing}")

    assert APPEAL_MARK in plain_readability(with_appeal)
    assert extract_main_content(with_appeal) == extract_main_content(html)


def page_with_main(content: str) -> str:
    """A page with a big menu, a footer and the given content of <main>."""
    menu = "".join(f'<li><a href="#">Section {i}: news and reports</a></li>' for i in range(60))
    return (
        f"<html><body><nav><ul>{menu}</ul></nav><main>{content}</main>"
        "<footer><p>Footer text with the address and the phone number of the site.</p></footer></body></html>"
    )


SHORT_POST = "The town library opens at noon this Friday, because the heating is being repaired."
TEASER = "Another story of this site tells at length how the old bridge was built, and who paid for it. " * 5


def test_short_post_without_paragraphs_is_not_replaced_by_teaser_articles():
    teasers = f"<article><p>{TEASER}</p></article>" * 3
    html = page_with_main(f'<div class="content"><div>{SHORT_POST}</div></div>{teasers}')

    assert page_content._text_of_main_region(page_content._parse(html), SHORT_POST) is None


def test_short_post_named_like_a_notice_is_not_replaced_by_longer_text_beside_it():
    html = page_with_main(f'<div class="post paywall"><p>{SHORT_POST}</p></div><div class="related"><p>{TEASER}</p></div>')

    assert page_content._text_of_main_region(page_content._parse(html), SHORT_POST) is None


def test_short_post_with_a_paragraph_is_not_replaced_by_longer_text_beside_it():
    # Both lie in the same <main>, and Readability takes the post
    html = page_with_main(
        f'<div class="article-content"><p>{SHORT_POST}</p></div><div class="related"><div><p>{TEASER}</p></div></div>'
    )
    assert plain_readability(html) == SHORT_POST

    assert extract_main_content(html) == SHORT_POST


def test_single_article_wins_over_a_line_above_it():
    # One <article> beside the line is the article itself, not a teaser
    html = page_with_main(f'<div class="main-content"><div>You are reading page 7 of this site</div></div><article><p>{TEASER}</p></article>')
    article = page_content._text_of_main_region(page_content._parse(html), "You are reading page 7 of this site")

    assert article == TEASER.strip()


@pytest.mark.parametrize("post, is_replaced", [
    pytest.param(SHORT_POST, True, id="article longer than the menu line"),
    pytest.param("Closed today.", False, id="nothing longer"),
])
def test_menu_line_is_replaced_by_any_longer_article(post, is_replaced):
    line = "This page always uses the small font size of your browser."
    html = page_with_main(f"<nav><p>{line}</p></nav><section><p>{post}</p></section>")

    assert page_content._text_of_main_region(page_content._parse(html), line) == (post if is_replaced else None)


def test_short_text_without_paragraphs_needs_a_clearly_longer_article():
    # The line lies in the page body itself, so a little longer text beside it proves nothing
    html = page_with_main(f"<div>{SHORT_POST}</div><div><p>{SHORT_POST[::-1]} One more line.</p></div>")

    assert page_content._text_of_main_region(page_content._parse(html), SHORT_POST) is None


def test_article_in_several_blocks_is_taken_whole():
    first, second = f"First part. {TEASER}", f"Second part. {SHORT_POST}"
    html = page_with_main(f"<div>Library news</div><div><div><p>{first}</p><p>{first}</p></div><div><p>{second * 4}</p></div></div>")

    text = page_content._text_of_main_region(page_content._parse(html), "Library news")
    assert text.startswith("First part.") and "Second part." in text


def test_neighbour_blocks_without_a_line_break_are_separate_lines():
    blocks = f"<h2>Opening hours</h2><p>{SHORT_POST}</p><ul><li>Monday</li><li>Friday</li></ul>"
    html = page_with_main(f"<div>Library news</div><div>{blocks}</div>")

    text = page_content._text_of_main_region(page_content._parse(html), "Library news")
    assert text == f"Opening hours\n{SHORT_POST}\nMonday\nFriday"
