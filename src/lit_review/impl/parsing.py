"""Full-text parsers (LitKit `Parser`) for the upload types of the retrieval stage: PDF (pypdf
text layer), JATS XML (Europe PMC / PMC) and HTML. Each gives one canonical text with sections
and paragraphs as offsets into it; sentences are left to a segmenter."""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from bisect import bisect_left
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar

import pypdf
from litkit.llm import current_run_id
from litkit.schemas import (
    CitationMarker,
    Document,
    Paragraph,
    Provenance,
    Reference,
    RetrievalResult,
    Section,
)


class _Builder:
    """Appends paragraphs to one text (blank line between them), keeping offsets."""

    def __init__(self):
        self.text = ""
        self.sections: list[Section] = []
        self.citations: list[CitationMarker] = []

    def section(self, sid: str, title: str = "", kind: str = "body") -> Section:
        s = Section(id=sid, title=title, kind=kind)
        self.sections.append(s)
        return s

    def paragraph(self, sec: Section, text: str, kind: str = "paragraph", markers=(), table_id=None) -> None:
        """markers: (start, end, ref_ids) relative to the stripped `text`."""
        text = text.strip()
        if not text:
            return
        if self.text:
            self.text += "\n\n"
        start = len(self.text)
        self.text += text
        sec.paragraphs.append(Paragraph(id=f"{sec.id}.p{len(sec.paragraphs) + 1}", kind=kind, start=start,
                                        end=len(self.text), table_id=table_id))
        self.citations += [CitationMarker(marker=self.text[start + a:start + b], start=start + a, end=start + b,
                                          ref_ids=refs) for a, b, refs in markers]

    def document(self, parser, result: RetrievalResult, title: str = "", **kw) -> Document:
        main = result.main
        if not self.text:
            raise ValueError(f"{main.path}: no text found")
        return Document(
            document_id=f"{result.paper_id}:fulltext:{parser.name}-{parser.version}:{main.sha256[:12]}",
            paper_id=result.paper_id, kind="fulltext", title=title, text=self.text,
            sections=[s for s in self.sections if s.paragraphs], citations=self.citations,
            parser=parser.name, parser_version=parser.version, source_sha256=main.sha256,
            provenance=Provenance(producer=parser.name, run_id=current_run_id() or "parse", input_hash=main.sha256),
            **kw)


# --- PDF -------------------------------------------------------------------------

logging.getLogger("pypdf").setLevel(logging.ERROR)  # one broken font map can log thousands of lines


def _valid(text: str) -> str:
    """Surrogate pairs joined, lone surrogates (broken font maps, e.g. math italics) replaced by
    U+FFFD: the text must be valid UTF-8 to be stored."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")



def _page_text(page) -> str:
    """The page's text; "" when pypdf cannot read it. A font descriptor with several embedded
    font files (which pypdf refuses) is read again with only the first, in memory."""
    try:
        return page.extract_text() or ""
    except Exception as e:  # noqa: BLE001 (pypdf raises many kinds on broken pages): page dropped
        if "More than one /FontFile" not in str(e):
            return ""
    fonts = (page.get("/Resources") or {}).get("/Font") or {}
    for ref in fonts.values():
        font = ref.get_object()
        for desc in [font.get("/FontDescriptor"),
                     *(d.get_object().get("/FontDescriptor") for d in font.get("/DescendantFonts") or [])]:
            desc = desc.get_object() if desc is not None else None
            files = [k for k in ("/FontFile", "/FontFile2", "/FontFile3") if desc is not None and k in desc]
            for k in files[1:]:
                del desc[k]
    try:
        return page.extract_text() or ""
    except Exception:  # noqa: BLE001 (pypdf raises many kinds on broken pages): page dropped
        return ""


class PdfParser:
    """Text layer of a PDF via pypdf, one section per page: paragraphs split on blank lines,
    hyphenated line breaks joined, empty pages dropped, and pages pypdf cannot read (broken
    fonts or streams) skipped, so one bad page does not lose the paper. No layout analysis,
    no OCR."""

    name = "pdf"
    version = f"2-pypdf{pypdf.__version__}"
    formats: ClassVar[set[str]] = {"pdf"}

    def parse(self, result: RetrievalResult) -> Document:
        b = _Builder()
        for i, page in enumerate(pypdf.PdfReader(result.main.path).pages, 1):
            sec = b.section(f"page{i}", f"Page {i}")
            for block in re.split(r"\n\s*\n", _valid(_page_text(page))):
                block = re.sub(r"(?<=\w)-\n(?=[a-zﬀ-ﬆ])", "", block)  # evalu-|ation (also ﬁ ligatures)
                block = re.sub(r"(?<=\w)-\n(?=[A-Z0-9])", "-", block)  # GPT-|4o
                b.paragraph(sec, " ".join(block.split()))
        return b.document(self, result)


# --- JATS XML --------------------------------------------------------------------


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _inline(el: ET.Element | None) -> tuple[str, list[tuple[int, int, list[str]]]]:
    """Text of an element with whitespace collapsed (tables and figures left out), and the
    spans of its bibliography xrefs."""
    if el is None:
        return "", []
    parts: list[str] = []
    markers = []

    def walk(e: ET.Element):
        if e.text:
            parts.append(e.text)
        for child in e:
            name = _local(child.tag)
            if name in ("table-wrap", "fig"):
                pass  # their own paragraphs
            elif name == "xref" and child.get("ref-type") == "bibr":
                pos = sum(map(len, parts))
                walk(child)
                markers.append((pos, sum(map(len, parts)), (child.get("rid") or "").split()))
            else:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(el)
    raw = "".join(parts)
    out, index = [], []  # collapsed characters, and their positions in raw
    for i, ch in enumerate(raw):
        if ch.isspace():
            if out and out[-1] == " ":
                continue
            ch = " "
        out.append(ch)
        index.append(i)
    text = "".join(out)
    lead = len(text) - len(text.lstrip())
    text = text.strip()

    def pos(i: int) -> int:
        return min(max(bisect_left(index, i) - lead, 0), len(text))

    spans = [(pos(a), pos(b), refs) for a, b, refs in markers if refs]
    return text, [s for s in spans if s[0] < s[1]]


class JatsParser:
    """JATS / NLM XML: title, abstract, body sections, table rows and captions, figure
    captions, references and in-text citation markers."""

    name = "jats"
    version = "1"
    formats: ClassVar[set[str]] = {"jats-xml"}

    def parse(self, result: RetrievalResult) -> Document:
        root = ET.fromstring(Path(result.main.path).read_bytes())
        b = _Builder()
        refs = self._references(root)
        known = {r.ref_id for r in refs}

        def para(sec: Section, el: ET.Element, kind: str = "paragraph", table_id=None):
            text, markers = _inline(el)
            markers = [(x, y, [r for r in ids if r in known]) for x, y, ids in markers]
            b.paragraph(sec, text, kind, [m for m in markers if m[2]], table_id)

        meta = root.find(".//{*}article-meta")
        title = _inline(meta.find(".//{*}article-title") if meta is not None else None)[0]
        b.paragraph(b.section("title", kind="title"), title, "title")
        for k, abstract in enumerate(meta.findall("{*}abstract") if meta is not None else [], 1):
            sec = b.section("abstract" if k == 1 else f"abstract{k}", "Abstract", "abstract")
            for p in abstract.findall(".//{*}p"):
                para(sec, p, "abstract")
        body = root.find(".//{*}body")
        if body is not None:
            self._sections(body, b, para, "", [0])
        lic = root.find(".//{*}license")
        return b.document(self, result, title, references=refs,
                          licence=lic.get("{http://www.w3.org/1999/xlink}href") if lic is not None else None)

    def _sections(self, el: ET.Element, b: _Builder, para, prefix: str, counter: list[int]) -> None:
        """One section per <sec> (nested titles joined with ' / '); loose body paragraphs go
        into a "Body" section."""
        counter[0] += 1
        title = _inline(el.find("{*}title"))[0] if _local(el.tag) == "sec" else ""
        full = " / ".join(x for x in (prefix, title) if x)
        sec = b.section(f"sec{counter[0]}", full or "Body")
        for child in el:
            name = _local(child.tag)
            if name == "p":
                para(sec, child)
                for f in child.iter():
                    if _local(f.tag) in ("table-wrap", "fig"):
                        self._float(f, b, para)
            elif name in ("table-wrap", "fig"):
                self._float(child, b, para)
            elif name == "sec" and child.get("sec-type") != "ref-list":
                self._sections(child, b, para, full, counter)

    @staticmethod
    def _float(el: ET.Element, b: _Builder, para) -> None:
        tid = el.get("id") or f"float{len(b.sections) + 1}"
        sec = b.section(f"{tid}.sec", _inline(el.find("{*}label"))[0],
                        "table" if _local(el.tag) == "table-wrap" else "body")
        cap = el.find("{*}caption")
        if cap is not None:
            para(sec, cap, "caption", tid)
        for tr in el.findall(".//{*}tr"):
            cells = [_inline(c)[0] for c in tr if _local(c.tag) in ("td", "th")]
            b.paragraph(sec, " | ".join(cells), "table_row", table_id=tid)

    @staticmethod
    def _references(root: ET.Element) -> list[Reference]:
        refs = []
        for ref in root.findall(".//{*}ref-list//{*}ref"):
            if not ref.get("id"):
                continue
            ids = {p.get("pub-id-type"): (p.text or "").strip() for p in ref.findall(".//{*}pub-id")}
            cit = next((c for c in ref if _local(c.tag) in ("mixed-citation", "element-citation", "citation")), ref)
            refs.append(Reference(ref_id=ref.get("id"), raw=_inline(cit)[0],
                                  title=_inline(cit.find("{*}article-title"))[0],
                                  year=(cit.findtext("{*}year") or "").strip(), pmid=ids.get("pmid"),
                                  doi=ids.get("doi"), pmcid=ids.get("pmcid") or ids.get("pmc")))
        return refs


# --- HTML ------------------------------------------------------------------------

_BLOCKS = {"p", "div", "li", "blockquote", "pre", "tr", "dd", "dt", "figcaption", "caption", "section",
           "article", "br", "table", "ul", "ol", "header", "footer", "main"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_SKIP = {"script", "style", "noscript", "nav", "head", "svg", "template"}


class _HtmlText(HTMLParser):
    """Collects (heading, [paragraphs]) blocks; a heading starts a new block."""

    def __init__(self):
        super().__init__()
        self.title, self.blocks = "", [["", []]]
        self.buf: list[str] = []
        self.skip = 0
        self.in_title = self.in_heading = False

    def flush(self):
        text = " ".join("".join(self.buf).split())
        self.buf = []
        if not text:
            return
        if self.in_heading:
            self.blocks.append([text, []])
        else:
            self.blocks[-1][1].append(text)

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in _BLOCKS or tag in _HEADINGS:
            self.flush()
            self.in_heading = tag in _HEADINGS

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(self.skip - 1, 0)
        elif tag == "title":
            self.in_title = False
        elif tag in _BLOCKS or tag in _HEADINGS:
            self.flush()
            self.in_heading = False
        elif tag in ("td", "th"):
            self.buf.append(" | ")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.buf.append(data)


class HtmlParser:
    """HTML page: one section per heading, one paragraph per block element; scripts, styles
    and navigation dropped. The <title> (or first heading) is the document title."""

    name = "html"
    version = "1"
    formats: ClassVar[set[str]] = {"html"}

    def parse(self, result: RetrievalResult) -> Document:
        h = _HtmlText()
        h.feed(Path(result.main.path).read_bytes().decode("utf-8", errors="replace"))
        h.close()
        h.flush()
        b = _Builder()
        title = " ".join(h.title.split()) or next((t for t, _ in h.blocks if t), "")
        for i, (heading, paras) in enumerate(h.blocks):
            sec = b.section(f"sec{i}", heading or "Body")
            for p in paras:
                b.paragraph(sec, p.strip(" |"))
        return b.document(self, result, title)


def parsers(cfg) -> list:
    return [PdfParser(), JatsParser(), HtmlParser()]
