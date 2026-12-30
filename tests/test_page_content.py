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


def test_nested_comments_are_not_taken_for_the_article():
    # A discussion where every answer lies inside the comment it answers
    depth = 100
    thread = "".join(f'<div class="comment"><p>Reader {i} writes a long answer.</p>' for i in range(depth)) + "</div>" * depth
    html = load("short_article.html").replace("</article>", f"</article>{thread}", 1)

    text = extract_main_content(html)
    assert "The town library opens at noon this Friday" in text
    assert "writes a long answer" not in text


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


# Saved Wikipedia articles whose first sentence or a single paragraph hid the fault: file, start of the wrong text
# without the checks, first sentence, a later line
WIKIPEDIA_PIECES = [
    pytest.param(
        "wikipedia_warszawa_rakowiec.html", "Toggle the table of contents\nWarszawa Rakowiec railway station",
        "Warszawa Rakowiec railway station is a railway station", "References", id="title repeated by the first sentence",
    ),
    pytest.param(
        "wikipedia_limburg.html", "Z Wikipedii, wolnej encyklopedii\nW mieście rozwinął się",
        "Limburg an der Lahn, Limburg a.d. Lahn – miasto", "W mieście rozwinął się przemysł", id="one paragraph of several sections",
    ),
]


@pytest.mark.parametrize("name, wrong_start, first_sentence, later_line", WIKIPEDIA_PIECES)
def test_title_or_piece_of_a_wikipedia_article_is_replaced_by_the_article(name, wrong_start, first_sentence, later_line):
    html = load(name)
    assert plain_readability(html).startswith(wrong_start)

    text = extract_main_content(html)
    assert first_sentence in text and later_line in text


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


# Longer than a menu line, but no sentence and shorter than the article
TITLE = "The town library of the old river quarter"
ARTICLE_START = f"{TITLE} was built in 1902 and stands beside the bridge."


@pytest.mark.parametrize("title", [
    pytest.param(f"<h1>{TITLE}</h1>", id="heading"),
    pytest.param(f'<div class="title">{TITLE}</div>', id="plain element"),
    pytest.param(f"<p>{TITLE}</p>", id="paragraph"),
    pytest.param(f'<header><span id="firstHeading">{TITLE}</span></header>', id="page header"),
    pytest.param(f"<figure><figcaption>{TITLE}</figcaption></figure>", id="caption"),
])
def test_title_repeated_by_the_first_sentence_is_not_the_article(title):
    html = page_with_main(f"{title}<div><p>{ARTICLE_START}</p><p>{TEASER}</p></div>")

    text = page_content._text_of_main_region(page_content._parse(html), TITLE)
    assert ARTICLE_START in text and TEASER.strip() in text


@pytest.mark.parametrize("label", [
    pytest.param("<h1>Who built the town library?</h1>", id="heading"),
    pytest.param("<figure><figcaption>Who built the town library?</figcaption></figure>", id="caption"),
    pytest.param('<ol class="references"><li>Who built the town library?</li></ol>', id="source"),
])
def test_sentence_in_a_heading_caption_or_source_is_not_the_article(label):
    # Even an article that is only a little longer wins
    html = page_with_main(f"{label}<div><p>Nobody knows who built it today.</p></div>")

    text = page_content._text_of_main_region(page_content._parse(html), "Who built the town library?")
    assert "Nobody knows who built it today." in text


@pytest.mark.parametrize("post", [
    pytest.param(f'<div class="post content">{SHORT_POST} {SHORT_POST}</div>', id="plain text"),
    pytest.param(f'<div class="post content">{SHORT_POST}<br><br>{SHORT_POST}</div>', id="line breaks"),
    pytest.param(f'<div class="post content"><ul><li>{SHORT_POST}</li><li>{SHORT_POST}</li></ul></div>', id="list"),
])
def test_short_post_without_paragraphs_is_not_replaced_by_longer_paragraphs_beside_it(post):
    html = page_with_main(f'{post}<div class="related"><p>{TEASER}</p></div>')
    assert "town library" in plain_readability(html)

    assert extract_main_content(html) == plain_readability(html)


def test_one_of_many_paragraphs_is_replaced_by_the_article_they_stand_in():
    # Only paragraphs right beside it count; the same text in another block may be a teaser
    paragraphs = f"<p>{SHORT_POST}</p><p>{TEASER}</p><p>{ARTICLE_START}</p>"
    text = page_content._text_of_main_region(page_content._parse(page_with_main(f"<div>{paragraphs}</div>")), SHORT_POST)

    assert text == f"{SHORT_POST}\n{TEASER.strip()}\n{ARTICLE_START}"


def wiki_article(content: str) -> str:
    """A page of a wiki with the given article."""
    return page_with_main(f'<h1>Glis</h1><div class="mw-body-content"><div class="mw-content-ltr mw-parser-output">{content}</div></div>')


@pytest.mark.parametrize("line, content", [
    pytest.param("Wikimedia Commons has media related to Glis.", "<div>Wikimedia Commons has media related to Glis.</div>", id="box in the article"),
    pytest.param("Glis fossils were found in many places of Europe.", "<section><p>Glis fossils were found in many places of Europe.</p></section>", id="one section"),
    pytest.param("From Wikipedia, the free encyclopedia.", '<div class="noprint">From Wikipedia, the free encyclopedia.</div>', id="line left out of the print"),
])
def test_wiki_article_is_taken_whole(line, content):
    html = wiki_article(f"<section><p>Glis is a genus of rodent.</p></section>{content}<section><p>It has one living species.</p></section>")

    text = page_content._text_of_main_region(page_content._parse(html), line)
    assert text.startswith("Glis is a genus of rodent.") and text.endswith("It has one living species.")
    assert "noprint" not in content or line not in text


def test_coordinates_marked_like_a_wiki_article_are_not_taken():
    # Longer than the only sentence of the article
    coordinates = f'<div class="mw-parser-output">Coordinates: {"38.4206 N, 121.5272 W; " * 4}</div>'
    html = wiki_article("<p>Clarksburg is a place in Yolo County.</p>").replace("<h1>", f"{coordinates}<h1>")

    text = page_content._text_of_main_region(page_content._parse(html), "From Wikipedia, the free encyclopedia")
    assert text == "Clarksburg is a place in Yolo County."


def test_wiki_article_that_is_only_a_list_is_found():
    html = wiki_article("<ul><li>Glis, a genus of rodent</li><li>Glis, a river in Switzerland</li></ul>")

    text = page_content._text_of_main_region(page_content._parse(html), "From Wikipedia, the free encyclopedia")
    assert text == "Glis, a genus of rodent\nGlis, a river in Switzerland"


@pytest.mark.parametrize("attribute", [
    *(pytest.param(f'role="{role}"', id=role) for role in sorted(page_content.SIDE_ROLES)),
    pytest.param("hidden", id="hidden"),
])
def test_side_and_hidden_parts_are_left_out_of_the_article(attribute):
    html = page_with_main(f"<div>Library news</div><div><p>{SHORT_POST}</p></div><div {attribute}><p>{TEASER}</p></div>")

    assert page_content._text_of_main_region(page_content._parse(html), "Library news") == SHORT_POST


def test_answer_of_readability_from_a_side_part_is_not_taken():
    # Readability likes the long text of the <aside>; the article is the short text beside it
    aside = f'<aside><div class="article content">{f"<p>{TEASER}, {TEASER}</p>" * 4}</div></aside>'
    main = f'{aside}<div class="menu"><div><p>{SHORT_POST}</p></div></div>'
    html = page_with_main(main).replace("<main>", "<div>You are reading page 7 of this site</div><main>")
    assert "how the old bridge was built" in plain_readability(f"<html><body><main>{main}</main></body></html>")

    assert page_content._text_of_main_region(page_content._parse(html), "You are reading page 7 of this site") == SHORT_POST


@pytest.mark.parametrize("name", ["banner", "comment"])
def test_nested_blocks_do_not_multiply_the_work(name, monkeypatch):
    # All text that is read, counted instead of timed: the same page with deeper nesting must not cost more
    line = "A stray line beside the article of this page"
    squash = page_content._squash

    def characters_read(depth: int) -> int:
        blocks = f'<div class="{name}">' * depth + f"<div>{line}</div>" + f"<div><p>{TEASER}</p></div>" * 50 + "</div>" * depth
        read = []
        monkeypatch.setattr(page_content, "_squash", lambda text: read.append(len(text)) or squash(text))
        page_content._find_better_text(page_with_main(blocks), line)
        return sum(read)

    assert characters_read(depth=200) < 1.5 * characters_read(depth=2)


@pytest.mark.parametrize("line, is_text", [
    ("Closed today.", True),
    ("本日休館。", True),
    ("He said: “Closed.”[1][2]", True),
    ("x" * page_content.TEXT_LINE_MIN_LENGTH, True),
    ("From Wikipedia, the free encyclopedia", False),
    ("By John Smith, 3 March", False),
    ("", False),
])
def test_a_line_that_reads_as_text(line, is_text):
    assert page_content._reads_as_text(page_content._squash(line)) is is_text


def test_teaser_articles_are_left_out_of_the_article():
    teasers = f"<article><p>{TEASER}</p></article>" * 3
    html = page_with_main(f"<div>Library news</div><div><p>{SHORT_POST}</p></div>{teasers}")

    assert page_content._text_of_main_region(page_content._parse(html), "Library news") == SHORT_POST


@pytest.mark.parametrize("share, is_replaced", [
    pytest.param(1.5, True, id="a little longer than the article"),
    pytest.param(3, False, id="much longer than the article"),
])
def test_text_outside_main_is_replaced_by_a_shorter_article(share, is_replaced):
    notice = f"{'Please help us, dear reader. ' * 20}"[:int(share * len(SHORT_POST))]
    html = page_with_main(f"<div><p>{SHORT_POST}</p></div>").replace("<main>", f"<div>{notice}</div><main>")

    text = page_content._text_of_main_region(page_content._parse(html), notice)
    assert text == (SHORT_POST if is_replaced else None)
