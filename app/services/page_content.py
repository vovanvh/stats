"""Main text of a scraped page: Readability, plus the checks that keep a banner from being taken for the article."""
import re
from bisect import bisect_left
from typing import Callable, Dict, List, Optional, Set, Tuple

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

# Tags and ARIA roles of menus and other parts beside the article
SIDE_TAGS = frozenset({"nav", "aside", "footer", "button", "select", "textarea", "script", "style", "noscript"})
SIDE_ROLES = frozenset({"navigation", "complementary", "contentinfo", "search"})

# Words of an id or class of the parts around a wiki article: facts, links to other articles, maintenance and stub
# notes, and everything the wiki leaves out of the printed article ("From Wikipedia, the free encyclopedia")
SIDE_TOKENS = frozenset({"infobox", "taxobox", "navbox", "ambox", "asbox", "hatnote", "noprint"})

# Headings and captions name an article or a picture; a sentence of the article may repeat them word for word
LABEL_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "caption", "figcaption"})

# Words of an id or class of a list of sources
SOURCE_TOKENS = frozenset({"references", "reflist"})

# A line reads as text when it ends like a sentence, also before a closing quote or a "[1]", or has this many characters
TEXT_LINE_MIN_LENGTH = 100
_SENTENCE_END = re.compile(r"[.!?…。！？।؟۔։]([\"'»”’)\]]|\[[^\[\]]*\])*$")

# The article is the lowest element that holds at least this share of the paragraph text
ARTICLE_MIN_PARAGRAPH_SHARE = 0.8

# Elements that are only a piece of an article, never the whole of it
PIECE_TAGS = frozenset({"p", "section", "blockquote"})

# Elements that end a line of text
BLOCK_TAGS = (
    "p", "div", "section", "article", "blockquote", "pre", "ul", "ol", "li", "dl", "dt", "dd", "table", "tr",
    "figure", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6",
)

# ARIA roles of a notice laid over the page
NOTICE_ROLES = frozenset({"dialog", "alertdialog"})

# Elements that hold the page or its article: never removed as a notice
PROTECTED_TAGS = frozenset({"html", "body", "main", "article"})

# Elements a page marks as its main part
MAIN_REGION_XPATH = "descendant-or-self::*[self::main or self::article or @role='main' or @itemprop='articleBody']"

# The article of a MediaWiki page
WIKI_ARTICLE_XPATH = "descendant-or-self::*[contains(concat(' ', @class, ' '), ' mw-parser-output ')]"

# Elements whose text a reader never sees
UNSEEN_TAGS = frozenset({"script", "style", "noscript"})

# Splits an id or class into words: at any non-letter and at a camelCase border
_WORD_BORDER = re.compile(r"[^A-Za-z]+|(?<=[a-z])(?=[A-Z])")


class _TextIndex:
    """
    Visible text of a tree without whitespace, and the place of every element in it, read in one pass.
    A question about one element costs almost nothing, so blocks nested in each other are not read again and again.
    The tree must not change while its index is used.
    """

    def __init__(self, tree: lxml_html.HtmlElement):
        self._spans: Dict[lxml_html.HtmlElement, Tuple[int, int]] = {}
        # Length of the text outside links: a menu is made of links, an article is not
        self._own_lengths: Dict[lxml_html.HtmlElement, int] = {}
        self._places: Dict[str, List[int]] = {}

        parts: List[str] = []
        length = own_length = unseen = links = 0
        opened: List[Tuple[int, int]] = []

        for event, node in etree.iterwalk(tree, events=("start", "end", "comment", "pi")):
            if event == "start":
                opened.append((length, own_length))
                unseen += node.tag in UNSEEN_TAGS
                links += node.tag == "a"
                text = node.text
            else:
                if event == "end":
                    start, own_start = opened.pop()
                    self._spans[node] = (start, length)
                    self._own_lengths[node] = own_length - own_start
                    unseen -= node.tag in UNSEEN_TAGS
                    links -= node.tag == "a"
                # The text after the tree itself is not a part of it
                text = node.tail if node is not tree else None

            if text and not unseen:
                part = _squash(text)
                parts.append(part)
                length += len(part)
                own_length += 0 if links else len(part)

        self._text = "".join(parts)
        self.main_regions: List[lxml_html.HtmlElement] = tree.xpath(MAIN_REGION_XPATH)
        self._around_main_region = _with_ancestors(self.main_regions)
        self._around_main_tag = _with_ancestors([region for region in self.main_regions if region.tag == "main"])

    def text(self, element: lxml_html.HtmlElement) -> str:
        """Visible text of an element, without whitespace."""
        start, end = self._spans[element]
        return self._text[start:end]

    def length(self, element: lxml_html.HtmlElement) -> int:
        """Length of the visible text of an element."""
        start, end = self._spans[element]
        return end - start

    def own_length(self, element: lxml_html.HtmlElement) -> int:
        """Length of the visible text of an element outside links."""
        return self._own_lengths[element]

    def holds(self, element: lxml_html.HtmlElement, line: str) -> bool:
        """Whether the visible text of an element holds a line; an empty line is held by nothing."""
        if not line:
            return False

        # All places of the line are looked up once
        if line not in self._places:
            places, place = [], self._text.find(line)
            while place >= 0:
                places.append(place)
                place = self._text.find(line, place + len(line))
            self._places[line] = places

        places = self._places[line]
        start, end = self._spans[element]
        first = bisect_left(places, start)
        return first < len(places) and places[first] + len(line) <= end

    def is_around_main_region(self, element: lxml_html.HtmlElement) -> bool:
        """Whether an element is a part the page marks as main, or holds one."""
        return element in self._around_main_region

    def is_around_main_tag(self, element: lxml_html.HtmlElement) -> bool:
        """Whether an element is a <main> or holds one."""
        return element in self._around_main_tag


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
    Tries the page without its notices first, then checks the result against the part the page itself marks as main.
    """
    tree = _parse(html_content)
    index = _TextIndex(tree)
    if len(_squash(main_text)) >= MAIN_TEXT_MIN_SHARE * index.length(tree):
        return None

    # A discussion is often longer than a short article, so it is never a candidate; a block that holds the main text
    # is the article itself, only named like a discussion
    line = _longest_line(main_text)
    _drop_blocks(tree, lambda block: _is_comment_block(block, index) and not index.holds(block, line))
    # The page without its notices may still give only a line beside the article, so the second check always runs
    without_notices = _text_without_notices(tree, main_text)
    return _text_of_main_region(tree, main_text if without_notices is None else without_notices) or without_notices


def _text_without_notices(tree: lxml_html.HtmlElement, main_text: str) -> Optional[str]:
    """
    Text of the page after its notice blocks are removed.
    Used only when the main text itself came from a removed block and the new text is clearly longer.
    """
    # The caller's tree stays whole for the next check
    page = _parse(_serialize(tree))
    index = _TextIndex(page)
    if not _drop_blocks(page, lambda block: _is_notice_block(block, index)):
        return None

    found = _readability_tree(_serialize(page))
    line = _longest_line(main_text)
    came_from_notice = not line or line not in _squash(found.text_content())
    return _lines_of(found) if came_from_notice and _is_clearly_longer(found, main_text) else None


def _text_of_main_region(tree: lxml_html.HtmlElement, main_text: str) -> Optional[str]:
    """
    Text of the article inside the part the page marks as its main one; None means "keep the main text".
    A main text that already is the article of such a part, however short, stays.
    """
    index = _TextIndex(tree)
    regions = index.main_regions
    if not regions:
        return None

    # The smallest element around the main text: a short post may stand next to longer teaser articles
    line = _longest_line(main_text)
    around = [region for region in regions if index.holds(region, line)]
    if around:
        article = _without_side_blocks(min(around, key=index.length), line)
        return None if _holds_article(article, main_text) else _text_of_paragraphs(article, main_text)

    # The main text lies outside: Readability reads the longest element, and its answer is checked the same way
    region = max(regions, key=index.length)
    article = _without_side_blocks(region, "")
    found = _readability_tree(_serialize(region))
    found_text = _lines_of(found)
    if _is_clearly_longer(found, main_text) and _holds_article(article, found_text):
        return found_text
    # Text outside <main> is not the article; an <article> may be only a teaser, so it does not prove that
    is_whole_article = region.tag == "main" or region.get("role") == "main"
    return _text_of_paragraphs(article, main_text, is_whole_article)


def _without_side_blocks(region: lxml_html.HtmlElement, line: str) -> lxml_html.HtmlElement:
    """
    Copy of an element without menus, wiki boxes, notices and hidden parts.
    Several articles beside the given line of the main text are teasers and go too; a single one may be the article.
    """
    copy = _parse(_serialize(region)).find("body")
    index = _TextIndex(copy)

    others = [el for el in copy.xpath("./*//article[not(ancestor::article)]") if line and not index.holds(el, line)]
    teasers = set(others) if len(others) > 1 else set()

    def is_side_block(element: lxml_html.HtmlElement) -> bool:
        # The element itself is the only child of the new body
        if element is copy or element.getparent() is copy:
            return False
        # A block with the main text may be the article itself, only named like a notice ("post paywall")
        is_notice = _is_notice_block(element, index) and not index.holds(element, line)
        return element in teasers or _is_side_block(element) or is_notice

    _drop_blocks(copy, is_side_block)
    return copy


def _is_side_block(element: lxml_html.HtmlElement) -> bool:
    """A menu, a wiki box or a hidden part: text a reader does not take for the article."""
    return (
        element.tag in SIDE_TAGS
        or element.get("role") in SIDE_ROLES
        or element.get("hidden") is not None
        or bool(_name_words(element) & SIDE_TOKENS)
    )


def _holds_article(article: lxml_html.HtmlElement, main_text: str) -> bool:
    """
    Whether the main text is the article and not a line beside it (its title, "From Wikipedia, the free encyclopedia")
    or a small piece of it. A whole paragraph that reads as text proves it, a line found inside a paragraph does not.
    A post without paragraphs needs a line that reads as text and is not a heading, a caption or a source.
    """
    index = _TextIndex(article)
    if not index.holds(article, _longest_line(main_text)):
        return False

    # Without any paragraph there is nothing to compare with
    paragraphs = _paragraphs_of(article, index)
    if not paragraphs:
        return True

    text = _squash(main_text)
    own = [paragraph for paragraph in paragraphs if (words := index.text(paragraph)) in text and _reads_as_text(words)]

    # A wiki marks its article, so nearly all of its paragraphs are needed; any other line is a box, a list or a note
    if article.xpath(WIKI_ARTICLE_XPATH):
        return _length_of(own, index) >= ARTICLE_MIN_PARAGRAPH_SHARE * _length_of(paragraphs, index)
    if own:
        return not _is_piece(own, paragraphs, index)
    line = max(filter(_reads_as_text, map(_squash, main_text.splitlines())), key=len, default="")
    return index.holds(article, line) and not _is_label(article, index, line)


def _is_piece(
    own: List[lxml_html.HtmlElement], paragraphs: List[lxml_html.HtmlElement], index: _TextIndex
) -> bool:
    """
    Whether the paragraphs of the main text are only a small part of the article they stand in.
    Only paragraphs right beside them count: longer text in another block may be a teaser or an answer.
    """
    parents = {paragraph.getparent() for paragraph in own}
    beside = [paragraph for paragraph in paragraphs if paragraph.getparent() in parents]
    return _length_of(beside, index) > MAIN_TEXT_MIN_GAIN * _length_of(own, index)


def _reads_as_text(line: str) -> bool:
    """Whether a line without whitespace is a sentence or long; a title, a menu entry or a byline is neither."""
    return len(line) >= TEXT_LINE_MIN_LENGTH or _SENTENCE_END.search(line) is not None


def _is_label(article: lxml_html.HtmlElement, index: _TextIndex, line: str) -> bool:
    """Whether a line stands in a heading, a caption or a list of sources of the article."""
    return any(
        (element.tag in LABEL_TAGS or _name_words(element) & SOURCE_TOKENS) and index.holds(element, line)
        for element in article.iter(etree.Element)
    )


def _text_of_paragraphs(
    article: lxml_html.HtmlElement, main_text: str, is_whole_article: bool = False
) -> Optional[str]:
    """
    Text of a wiki article (it may be only a list), or of the lowest element that holds almost all paragraphs.
    None when it is too short to replace the main text; is_whole_article says that the main text lies outside <main>.
    """
    index = _TextIndex(article)
    held = _paragraph_lengths(article, index)
    # Small parts of a wiki page, such as its coordinates, may be marked like the article
    wiki_articles = article.xpath(WIKI_ARTICLE_XPATH)
    if wiki_articles:
        found = max(wiki_articles, key=lambda element: (held.get(element, 0), index.length(element)))
    else:
        found = _element_of_paragraphs(article, held)
    if found is None or not index.own_length(found):
        return None

    line, length, found_length = _longest_line(main_text), len(_squash(main_text)), index.length(found)
    if is_whole_article or wiki_articles:
        # A banner outside <main> or a box may be longer than a short article, so only a much shorter one is not trusted
        is_better = found_length * MAIN_TEXT_MIN_GAIN >= length
    elif not index.holds(article, line) or _is_label(article, index, line):
        # A menu line or a title is surely not the article: any longer text is better
        is_better = found_length > length
    else:
        # A main text that may be right needs a clearly longer one, and links do not count
        is_better = index.own_length(found) >= MAIN_TEXT_MIN_GAIN * length
    if not is_better:
        return None

    # Neighbour blocks may have no line break between them in the HTML
    for block in found.iter(*BLOCK_TAGS):
        if block is not found:
            block.tail = f"\n{block.tail or ''}"
    return _lines_of(found)


def _paragraph_lengths(article: lxml_html.HtmlElement, index: _TextIndex) -> Dict[lxml_html.HtmlElement, int]:
    """Length of the paragraph text in every element that holds some; empty without paragraphs."""
    held = {paragraph: index.length(paragraph) for paragraph in _paragraphs_of(article, index)}
    # Every element gets the paragraph text of its children, the last elements of the page first
    for element in reversed(list(article.iter(etree.Element))):
        if element in held and element is not article:
            parent = element.getparent()
            held[parent] = held.get(parent, 0) + held[element]
    return held


def _element_of_paragraphs(
    article: lxml_html.HtmlElement, held: Dict[lxml_html.HtmlElement, int]
) -> Optional[lxml_html.HtmlElement]:
    """The lowest element that holds almost all paragraph text of an article; None without paragraphs."""
    if not held:
        return None

    # Goes down while one child holds almost everything
    found, enough = article, ARTICLE_MIN_PARAGRAPH_SHARE * held[article]
    while (child := next((c for c in found.iterchildren(etree.Element) if held.get(c, 0) >= enough), None)) is not None:
        found = child
    while found.tag in PIECE_TAGS and found is not article:
        found = found.getparent()
    return found


def _paragraphs_of(element: lxml_html.HtmlElement, index: _TextIndex) -> List[lxml_html.HtmlElement]:
    """Paragraphs with text of their own; one made of links only is a menu line."""
    return [paragraph for paragraph in element.iter("p") if index.own_length(paragraph) > 0]


def _length_of(elements: List[lxml_html.HtmlElement], index: _TextIndex) -> int:
    """Length of the visible text of several elements together."""
    return sum(index.length(element) for element in elements)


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


def _is_notice_block(element: lxml_html.HtmlElement, index: _TextIndex) -> bool:
    """A dialog, or an element named as a banner; never the article or an element around it."""
    if element.tag in PROTECTED_TAGS:
        return False
    is_notice = (
        element.get("role") in NOTICE_ROLES
        or element.get("aria-modal") == "true"
        or bool(_name_words(element) & NOTICE_TOKENS)
    )
    # A page wrapper may be named after its banner ("has-cookie-banner")
    return is_notice and not index.is_around_main_region(element)


def _is_comment_block(element: lxml_html.HtmlElement, index: _TextIndex) -> bool:
    """A reader discussion or one comment of it; a single comment is often an <article> of its own."""
    if element.tag in PROTECTED_TAGS - {"article"}:
        return False
    return bool(_name_words(element) & COMMENT_TOKENS) and not index.is_around_main_tag(element)


def _name_words(element: lxml_html.HtmlElement) -> Set[str]:
    """Lower-case words of the element's id and class: "cookieConsent-box" gives cookie, consent, box."""
    names = f"{element.get('id', '')} {element.get('class', '')}"
    return {word.lower() for word in _WORD_BORDER.split(names) if word}


def _is_clearly_longer(found: lxml_html.HtmlElement, main_text: str) -> bool:
    """
    Whether the found text is long enough to replace the main text.
    Text of links does not count, so a menu never replaces a short article.
    """
    own_length = _TextIndex(found).own_length(found)
    return own_length > 0 and own_length >= MAIN_TEXT_MIN_GAIN * len(_squash(main_text))


def _longest_line(text: str) -> str:
    """Longest line of a text without whitespace, used to find the text again in another one."""
    return max((_squash(line) for line in text.splitlines()), key=len, default='')


def _visible_text(element: lxml_html.HtmlElement) -> str:
    """Text of an element without scripts and styles; whitespace is removed so that layout does not count."""
    return _TextIndex(element).text(element)


def _with_ancestors(elements: List[lxml_html.HtmlElement]) -> Set[lxml_html.HtmlElement]:
    """The given elements and all elements around them."""
    around: Set[lxml_html.HtmlElement] = set()
    for element in elements:
        # The elements around a known one are known too
        while element is not None and element not in around:
            around.add(element)
            element = element.getparent()
    return around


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
