"""Main text of a scraped page: Readability, plus the checks that keep a banner from being taken for the article."""
import re
from typing import Callable, List, Optional, Set

from lxml import etree
from lxml import html as lxml_html
from readability import Document

# Containers of site-wide notices on MediaWiki sites (the Wikipedia donation appeal); never part of an article
SITE_NOTICE_IDS = ("siteNotice", "centralNotice")

# A main text below this share of the visible page text is checked before it is trusted
MAIN_TEXT_MIN_SHARE = 0.2

# Another text replaces the main text only when it has at least this many times more text outside links
MAIN_TEXT_MIN_GAIN = 2

# Words of an id or class that mark a notice laid over or put before the article
NOTICE_TOKENS = frozenset({
    "banner", "donate", "donation", "fundraising", "cookie", "consent", "newsletter", "paywall", "popup", "modal",
})

# Words of an id or class that mark a reader discussion; it is never offered as the better text
COMMENT_TOKENS = frozenset({"comment", "comments"})

# ARIA roles of a notice laid over the page
NOTICE_ROLES = frozenset({"dialog", "alertdialog"})

# Elements that hold the page or its article: never removed as a notice
PROTECTED_TAGS = frozenset({"html", "body", "main", "article"})

# Elements a page marks as its main part
MAIN_REGION_XPATH = "descendant-or-self::*[self::main or self::article or @role='main' or @itemprop='articleBody']"

# Text nodes a reader can see
VISIBLE_TEXT_XPATH = ".//text()[not(ancestor::script or ancestor::style or ancestor::noscript)]"

# Text nodes inside links: a menu is made of them, an article is not
LINK_TEXT_XPATH = ".//a//text()"

# Splits an id or class into words: at any non-letter and at a camelCase border
_WORD_BORDER = re.compile(r"[^A-Za-z]+|(?<=[a-z])(?=[A-Z])")


def extract_main_content(html_content: str) -> Optional[str]:
    """
    Main text of a page, one line per text line; None when the page cannot be read.
    Readability picks the text; a text much shorter than the page is checked, and a clearly better one replaces it.
    """
    try:
        clean_html = _without_site_notice(html_content)
        main_text = _lines_of(_readability_tree(clean_html))
    except Exception as e:
        print(f"[SCRAPE] Error extracting main content: {e}")
        return None

    # A failed check never loses the text found above
    try:
        return _find_better_text(clean_html, main_text) or main_text
    except Exception as e:
        print(f"[SCRAPE] Error checking a short main content: {e}")
        return main_text


def _find_better_text(html_content: str, main_text: str) -> Optional[str]:
    """
    Looks for the article when the main text is suspiciously short; None means "keep the main text".
    Tries the page without its notices first, then the part the page itself marks as main.
    """
    tree = _parse(html_content)
    if len(_squash(main_text)) >= MAIN_TEXT_MIN_SHARE * len(_visible_text(tree)):
        return None

    # A discussion is often longer than a short article, so it is never a candidate; a block that holds the main text
    # is the article itself, only named like a discussion
    line = _longest_line(main_text)
    _drop_blocks(tree, lambda block: _is_comment_block(block) and not (line and line in _visible_text(block)))
    return _text_without_notices(tree, main_text) or _text_of_main_region(tree, main_text)


def _text_without_notices(tree: lxml_html.HtmlElement, main_text: str) -> Optional[str]:
    """
    Text of the page after its notice blocks are removed.
    Used only when the main text itself came from a removed block and the new text is clearly longer.
    """
    # The caller's tree stays whole for the next check
    page = _parse(_serialize(tree))
    if not _drop_blocks(page, _is_notice_block):
        return None

    found = _readability_tree(_serialize(page))
    line = _longest_line(main_text)
    came_from_notice = not line or line not in _squash(found.text_content())
    return _lines_of(found) if came_from_notice and _is_clearly_longer(found, main_text) else None


def _text_of_main_region(tree: lxml_html.HtmlElement, main_text: str) -> Optional[str]:
    """
    Text of the longest element the page marks as its main part.
    A main text that already lies in such an element is a real short article and stays.
    """
    regions = [(region, _visible_text(region)) for region in tree.xpath(MAIN_REGION_XPATH)]
    if not regions:
        return None

    # Any marked element counts: a short post may stand next to longer teaser articles
    line = _longest_line(main_text)
    if line and any(line in region_text for _, region_text in regions):
        return None

    longest_region, _ = max(regions, key=lambda item: len(item[1]))
    found = _readability_tree(_serialize(longest_region))
    return _lines_of(found) if _is_clearly_longer(found, main_text) else None


def _without_site_notice(html_content: str) -> str:
    """
    The page without the text of its site-wide notice.
    A page with no notice text is returned unchanged, so its main text cannot change either.
    """
    if not any(notice_id in html_content for notice_id in SITE_NOTICE_IDS):
        return html_content

    tree = _parse(html_content)
    notices = [el for notice_id in SITE_NOTICE_IDS for el in tree.xpath("//*[@id=$id]", id=notice_id)]
    if not any(_visible_text(notice) for notice in notices):
        return html_content

    for notice in notices:
        _drop(notice)
    return _serialize(tree)


def _readability_tree(html_content: str) -> lxml_html.HtmlElement:
    """The part of a page Readability takes for the article."""
    return lxml_html.fromstring(Document(html_content).summary())


def _lines_of(tree: lxml_html.HtmlElement) -> str:
    """Text of an element: stripped lines, without blank ones."""
    lines = [line.strip() for line in tree.text_content().splitlines() if line.strip()]
    return '\n'.join(lines)


def _drop_blocks(tree: lxml_html.HtmlElement, is_block: Callable[[lxml_html.HtmlElement], bool]) -> bool:
    """
    Removes every matching element from the tree; answers whether anything was removed.
    A block goes with all it holds, so nothing inside it is checked: a deep discussion is read once.
    """
    # Collected first: the tree must not change while it is walked
    blocks: List[lxml_html.HtmlElement] = []
    waiting: List[lxml_html.HtmlElement] = [tree]
    while waiting:
        element = waiting.pop()
        if is_block(element):
            blocks.append(element)
        else:
            waiting.extend(element.iterchildren(etree.Element, reversed=True))
    for block in blocks:
        _drop(block)
    return bool(blocks)


def _is_notice_block(element: lxml_html.HtmlElement) -> bool:
    """A dialog, or an element named as a banner; never the article or an element around it."""
    if element.tag in PROTECTED_TAGS:
        return False
    is_notice = (
        element.get("role") in NOTICE_ROLES
        or element.get("aria-modal") == "true"
        or bool(_name_words(element) & NOTICE_TOKENS)
    )
    # A page wrapper may be named after its banner ("has-cookie-banner")
    return is_notice and not element.xpath(MAIN_REGION_XPATH)


def _is_comment_block(element: lxml_html.HtmlElement) -> bool:
    """A reader discussion or one comment of it; a single comment is often an <article> of its own."""
    if element.tag in PROTECTED_TAGS - {"article"}:
        return False
    return bool(_name_words(element) & COMMENT_TOKENS) and not element.xpath(".//main")


def _name_words(element: lxml_html.HtmlElement) -> Set[str]:
    """Lower-case words of the element's id and class: "cookieConsent-box" gives cookie, consent, box."""
    names = f"{element.get('id', '')} {element.get('class', '')}"
    return {word.lower() for word in _WORD_BORDER.split(names) if word}


def _is_clearly_longer(found: lxml_html.HtmlElement, main_text: str) -> bool:
    """
    Whether the found text is long enough to replace the main text.
    Text of links does not count, so a menu never replaces a short article.
    """
    own_length = len(_squash(found.text_content())) - len(_squash(''.join(found.xpath(LINK_TEXT_XPATH))))
    return own_length > 0 and own_length >= MAIN_TEXT_MIN_GAIN * len(_squash(main_text))


def _longest_line(text: str) -> str:
    """Longest line of a text without whitespace, used to find the text again in another one."""
    return max((_squash(line) for line in text.splitlines()), key=len, default='')


def _visible_text(element: lxml_html.HtmlElement) -> str:
    """Text of an element without scripts and styles; whitespace is removed so that layout does not count."""
    return _squash(''.join(element.xpath(VISIBLE_TEXT_XPATH)))


def _squash(text: str) -> str:
    """The text without any whitespace."""
    return ''.join(text.split())


def _drop(element: lxml_html.HtmlElement) -> None:
    """Removes an element and keeps the text after it."""
    if element.getparent() is not None:
        element.drop_tree()


def _parse(html_content: str) -> lxml_html.HtmlElement:
    """Parses a page as UTF-8 bytes, like Readability does: an XML declaration in a string would raise."""
    parser = lxml_html.HTMLParser(encoding="utf-8")
    return lxml_html.document_fromstring(html_content.encode("utf-8", "replace"), parser=parser)


def _serialize(element: lxml_html.HtmlElement) -> str:
    """HTML of an element without the text that follows it."""
    return lxml_html.tostring(element, encoding="unicode", with_tail=False)
