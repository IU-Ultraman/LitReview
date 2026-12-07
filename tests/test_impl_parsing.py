"""The PDF, JATS and HTML parsers on small generated files, through LitKit's parse (which checks
the Document against the retrieved file) and through this pipeline's upload and parse."""
from pathlib import Path

from litkit.preparation.parsing import parse
from litkit.preparation.retrieval import register_upload
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from lit_review import preparation as prep
from lit_review.impl.parsing import HtmlParser, JatsParser, PdfParser, parsers

JATS = """<?xml version="1.0"?>
<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>
<title-group><article-title>Evaluating   agents</article-title></title-group>
<permissions><license xlink:href="https://creativecommons.org/licenses/by/4.0/"/></permissions>
<abstract><p>We review <italic>agent</italic> benchmarks.</p></abstract>
</article-meta></front>
<body><sec><title>Introduction</title>
<p>Agents are evaluated on tasks <xref ref-type="bibr" rid="R1">[1]</xref>.</p>
<sec><title>Scope</title><p>Only LLM agents.</p></sec>
<table-wrap id="T1"><label>Table 1</label><caption><p>Benchmarks.</p></caption>
<table><tr><th>Name</th><th>Tasks</th></tr><tr><td>WebArena</td><td>812</td></tr></table></table-wrap>
</sec></body>
<back><ref-list><ref id="R1"><mixed-citation>Zhou S. <article-title>WebArena</article-title>.
<year>2023</year>. <pub-id pub-id-type="doi">10.1/webarena</pub-id></mixed-citation></ref></ref-list></back>
</article>"""

HTML = """<html><head><title>Agent evaluation</title><style>p {color: red}</style></head>
<body><nav>Home | About</nav><script>var x = 1;</script>
<h1>Agent evaluation</h1><p>Intro &amp; motivation.</p>
<h2>Methods</h2><p>We ran <b>three</b> benchmarks.</p><table><tr><td>A</td><td>1</td></tr></table>
</body></html>"""


def make_pdf(path: Path, pages: list[list[str]]) -> Path:
    """A PDF whose pages show the given lines (Helvetica); "" is a blank line."""
    w = PdfWriter()
    font = w._add_object(DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                           NameObject("/Subtype"): NameObject("/Type1"),
                                           NameObject("/BaseFont"): NameObject("/Helvetica")}))
    for lines in pages:
        page = w.add_blank_page(612, 792)
        stream = DecodedStreamObject()
        stream.set_data("\n".join(["BT /F1 12 Tf 14 TL 72 720 Td", *(f"({x or ' '}) Tj T*" for x in lines), "ET"])
                        .encode())
        page[NameObject("/Contents")] = w._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    w.write(path)
    return path


def parse_one(parser, path: Path):
    res = parse([register_upload("P1", path, "run1")], parser, run_id="run1")
    assert not res.failures, res.failures
    return res.outputs[0]


def texts(doc) -> dict[str, list[str]]:
    return {s.id: [doc.text[p.start:p.end] for p in s.paragraphs] for s in doc.sections}


def test_pdf(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [["Agents are evalu-", "ated on tasks with GPT-", "4o.", "",
                                          "Second paragraph."], [], ["Page three."]])
    doc = parse_one(PdfParser(), pdf)
    assert texts(doc) == {"page1": ["Agents are evaluated on tasks with GPT-4o.", "Second paragraph."],
                          "page3": ["Page three."]}
    assert doc.parser_version.startswith("2-pypdf")


def test_pdf_text_is_valid_utf8():
    from lit_review.impl.parsing import _valid
    assert _valid("x \ud835\udc65 y") == "x \U0001d465 y"  # a surrogate pair is joined
    assert _valid("x \ud835 y") == "x \ufffd y"  # a lone one is replaced
    _valid("x \ud835 y").encode("utf-8")


def test_pdf_without_text_fails(tmp_path):
    res = parse([register_upload("P1", make_pdf(tmp_path / "a.pdf", [[]]), "run1")], PdfParser(), run_id="run1")
    assert not res.outputs and "no text" in res.failures[0].message


def test_jats(tmp_path):
    (tmp_path / "a.xml").write_text(JATS)
    doc = parse_one(JatsParser(), tmp_path / "a.xml")
    assert doc.title == "Evaluating agents"
    assert doc.licence == "https://creativecommons.org/licenses/by/4.0/"
    assert texts(doc) == {"title": ["Evaluating agents"], "abstract": ["We review agent benchmarks."],
                          "sec2": ["Agents are evaluated on tasks [1]."], "sec3": ["Only LLM agents."],
                          "T1.sec": ["Benchmarks.", "Name | Tasks", "WebArena | 812"]}
    assert [s.title for s in doc.sections][2:4] == ["Introduction", "Introduction / Scope"]
    assert [(c.marker, c.ref_ids) for c in doc.citations] == [("[1]", ["R1"])]
    ref = doc.references[0]
    assert (ref.ref_id, ref.title, ref.year, ref.doi) == ("R1", "WebArena", "2023", "10.1/webarena")


def test_html(tmp_path):
    (tmp_path / "a.html").write_text(HTML)
    doc = parse_one(HtmlParser(), tmp_path / "a.html")
    assert doc.title == "Agent evaluation"
    assert [(s.title, [doc.text[p.start:p.end] for p in s.paragraphs]) for s in doc.sections] == [
        ("Agent evaluation", ["Intro & motivation."]), ("Methods", ["We ran three benchmarks.", "A | 1"])]
    assert "var x" not in doc.text and "Home" not in doc.text


def test_upload_and_parse_in_project(tmp_path):
    """Every upload type is parsed by exactly one of the pipeline's parsers."""
    data = tmp_path / "data"
    files = {"P1": make_pdf(tmp_path / "P1.pdf", [["Hello."]]), "P2": tmp_path / "P2.xml",
             "P3": tmp_path / "P3.html", "P4": tmp_path / "P4.htm"}
    files["P2"].write_text(JATS)
    files["P3"].write_text(HTML)
    files["P4"].write_text(HTML)
    for pid, path in files.items():
        prep.upload(data, pid, path, run_id="up")
    for p in parsers(None):
        prep.parse_fulltexts(data, p, run_id="parse")
    docs = prep.fulltext_documents(data)
    assert {pid: d.parser for pid, d in docs.items()} == {"P1": "pdf", "P2": "jats", "P3": "html", "P4": "html"}


def test_pdf_page_pypdf_cannot_read_is_dropped():
    from lit_review.impl.parsing import _page_text

    class Broken(dict):
        def extract_text(self):
            raise RuntimeError("Reached maximum number of tokens per stream.")
    assert _page_text(Broken()) == ""


def test_a_project_can_be_moved_after_upload(tmp_path):
    """File paths inside the project are stored relative to it."""
    import json
    import shutil
    root = tmp_path / "a"
    data = root / "data"
    (data / "files").mkdir(parents=True)
    pdf = make_pdf(data / "files" / "P1.pdf", [["Hello."]])
    prep.upload(data, "P1", pdf, run_id="up")
    stored = json.loads((data / prep.RETRIEVAL).read_text())["artifacts"][0]["path"]
    assert stored == "data/files/P1.pdf"
    shutil.move(root, tmp_path / "b")
    moved = tmp_path / "b" / "data"
    assert prep.retrievals(moved)["P1"].main.path == str(tmp_path / "b" / "data" / "files" / "P1.pdf")
    prep.parse_fulltexts(moved, parsers(None)[0], run_id="parse")
    assert "P1" in prep.fulltext_documents(moved)
