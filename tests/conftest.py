"""Fake implementations of the LitKit interfaces: no network, no LLM. Real ones are LitKit's
shared implementations (`litkit.preparation`) and this pipeline's own in `lit_review.impl`; these
fakes only make the step order testable."""
from __future__ import annotations

import csv
import hashlib
import re
from datetime import date
from pathlib import Path

from litkit import evidence
from litkit.llm import current_run_id
from litkit.preparation.retrieval import file_sha256
from litkit.schemas import (
    Artifact,
    Classification,
    DedupResult,
    Document,
    ExtractionField,
    ExtractionForm,
    ExtractionRecord,
    Paper,
    Paragraph,
    Provenance,
    RetrievalAttempt,
    SearchResult,
    SearchRun,
    Section,
    Sentence,
)

TEXTS = {
    "P1": "Biobank cohort of adults. We enrolled 500 participants in a biobank.",
    "P3": "Diet in mice. Mice were fed a high fat diet.",
    "P4": "Biobank feasibility. The design is unclear. About 40 participants took part.",
}


def prov(producer: str) -> Provenance:
    return Provenance(producer=producer, run_id=current_run_id())


class FakeSearcher:
    source = "fake"

    def search(self, query, max_results, date_from=None, date_to=None, filters=None):
        papers = [Paper(paper_id=pid, title=t.split(". ")[0], abstract=t.split(". ", 1)[1], doi=f"10.1/{pid}")
                  for pid, t in TEXTS.items()]
        papers.append(Paper(paper_id="P2", title="Biobank cohort of adults", doi="10.1/P1"))  # duplicate of P1
        run = SearchRun(source=self.source, query=query, date_from=date_from, date_to=date_to,
                        run_at=date(2026, 11, 8), n_results=len(papers),
                        paper_ids=[p.paper_id for p in papers], provenance=prov("fake-search"))
        return SearchResult(run=run, papers=papers)


def dedup_by_doi(papers: list[Paper]) -> DedupResult:
    kept, merged = {}, {}
    for p in papers:
        first = kept.setdefault(p.doi or p.paper_id, p)
        if first is not p:
            merged.setdefault(first.paper_id, []).append(p.paper_id)
    return DedupResult(papers=list(kept.values()), merged=merged)


class FakeClassifier:
    strategy = "fake-rules"

    def classify(self, paper, document, task):
        text = document.text.lower()
        if task.task_id == "study-type":
            label = "review" if "review" in text else "primary"
            return Classification(paper_id=paper.paper_id, document_id=document.document_id, task_id=task.task_id,
                                  task_hash=task.hash(), labels=[label], confidence=0.9, provenance=prov(self.strategy))
        if "mice" in text:
            label, quote, conf, failed = "exclude", "Mice were fed", 0.9, ["E1"]
        elif "unclear" in text and task.input == "abstract":
            label, quote, conf, failed = "unsure", "The design is unclear", 0.5, []
        else:
            label, quote, conf, failed = "include", "participants", 0.9, []
        return Classification(paper_id=paper.paper_id, document_id=document.document_id, task_id=task.task_id,
                              task_hash=task.hash(), labels=[label], failed_criteria=failed, confidence=conf,
                              evidence=evidence.locate(quote, document)[:1], provenance=prov(self.strategy))


class FakeRetriever:
    """Has P1 only; every other paper needs an upload."""

    name = "fake-oa"

    def retrieve(self, paper, out_dir: Path):
        if paper.paper_id != "P1":
            return RetrievalAttempt(paper_id=paper.paper_id, source=self.name, status="not_found",
                                    provenance=prov(self.name))
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "P1.txt"
        path.write_text(TEXTS["P1"])
        return RetrievalAttempt(paper_id="P1", source=self.name, status="retrieved", provenance=prov(self.name),
                                artifacts=[Artifact(role="main", format="text", path=str(path),
                                                    sha256=file_sha256(path))])


class FakeParser:
    """Plain text: one section, one paragraph, sentences split at '. '."""

    name, version, formats = "fake-text", "1", {"text", "jats-xml"}

    def parse(self, result):
        text, sha = Path(result.main.path).read_text(), result.main.sha256
        sentences, start = [], 0
        for i, m in enumerate(re.finditer(r"[^.]+\.?", text)):
            s = m.group().strip()
            start = text.index(s, start)
            sentences.append(Sentence(id=f"s{i}", start=start, end=start + len(s)))
            start += len(s)
        para = Paragraph(id="p1", start=0, end=len(text), sentences=sentences)
        return Document(document_id=f"{result.paper_id}:fulltext:{sha[:12]}:v{self.version}", paper_id=result.paper_id,
                        kind="fulltext", text=text, sections=[Section(id="body", paragraphs=[para])],
                        parser=self.name, parser_version=self.version, source_sha256=sha,
                        provenance=Provenance(producer=self.name, input_hash=sha, run_id=current_run_id()))


class FakeDesigner:
    def draft(self, instructions, samples):
        return ExtractionForm(form_id="form", version=1, fields=[
            ExtractionField(name="sample_size", description="Number of participants", type="number", required=True)])


class FakeExtractor:
    strategy = "fake-regex"

    def extract(self, document, form, annotations):
        m = re.search(r"(\d+) participants", document.text)
        conf = 0.5 if "About" in document.text else 0.9
        rid = hashlib.sha1(document.document_id.encode()).hexdigest()[:8]
        return [ExtractionRecord(record_id=f"{rid}:sample_size", paper_id=document.paper_id,
                                 document_id=document.document_id, form_id=form.form_id,
                                 form_version=form.version, field="sample_size", value=float(m.group(1)),
                                 evidence=evidence.locate(m.group(), document), confidence=conf,
                                 provenance=prov(self.strategy))]


def fill(sheet: Path, out: Path, answers: list[dict]) -> None:
    """Writes `out` with one filled copy of every row of `sheet` per answer."""
    rows = list(csv.DictReader(sheet.open()))
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        for a in answers:
            for r in rows:
                w.writerow({**r, **a})


# --- a review project run through the workflow (tests/test_workflow.py) -----------------


def corpus(n: int, start: int = 1) -> list[Paper]:
    """Papers W001..: every 4th about mice (exclude), every 7th unclear (abstract unsure)."""
    out = []
    for i in range(start, start + n):
        if i % 4 == 0:
            abstract = "Mice were fed a high fat diet."
        elif i % 7 == 0:
            abstract = "The design is unclear. About 40 participants took part."
        else:
            abstract = "We enrolled 500 participants in a biobank."
        out.append(Paper(paper_id=f"W{i:03d}", title=f"Study {i}", abstract=abstract, doi=f"10.2/W{i:03d}"))
    return out


def gold(paper_id: str, stage: str = "abstract") -> str:
    """The right label; at full text every 5th paper turns out to be about mice too."""
    i = int(paper_id[1:])
    return "exclude" if i % 4 == 0 or (stage == "fulltext" and i % 5 == 0) else "include"


class JsonlImporter:
    """Reads LitKit Paper records (JSONL) as a database export."""

    def load(self, path, source, query, run_at, run_id):
        papers = [Paper.model_validate_json(line) for line in Path(path).read_text().splitlines() if line.strip()]
        run = SearchRun(source=source, query=query, run_at=run_at, n_results=len(papers),
                        paper_ids=[p.paper_id for p in papers], provenance=Provenance(producer="jsonl", run_id=run_id))
        return SearchResult(run=run, papers=papers)


class AllRetriever:
    """Retrieves every paper except those whose number ends in 9 (they need an upload)."""

    name = "fake-all"

    def retrieve(self, paper, out_dir: Path):
        if paper.paper_id.endswith("9"):
            return RetrievalAttempt(paper_id=paper.paper_id, source=self.name, status="not_found",
                                    provenance=prov(self.name))
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{paper.paper_id}.txt"
        extra = " Mice were used in a substudy." if int(paper.paper_id[1:]) % 5 == 0 else ""
        path.write_text(f"{paper.title}. {paper.abstract}{extra}")
        return RetrievalAttempt(paper_id=paper.paper_id, source=self.name, status="retrieved", provenance=prov(self.name),
                                artifacts=[Artifact(role="main", format="text", path=str(path), sha256=file_sha256(path))])


def make_classifier(cfg):
    return FakeClassifier()


def make_importer(cfg):
    return JsonlImporter()


def make_dedup(cfg):
    return dedup_by_doi


def make_retrievers(cfg):
    return [AllRetriever()]


def make_parsers(cfg):
    return [FakeParser()]


def extraction_gold(paper_id: str, field: str) -> str:
    """What a careful reviewer writes on an extraction sheet for the corpus papers."""
    text = next(p.abstract for p in corpus(60) if p.paper_id == paper_id)
    if field == "sample_size":
        return re.search(r"(\d+) participants", text).group(1)
    return "biobank" if "biobank" in text else "NR"


class FormFakeExtractor:
    """Fills the test form (sample_size: number, setting: category biobank | clinic) correctly."""

    strategy = "fake-form"

    def extract(self, document, form, annotations):
        rid = hashlib.sha1(document.document_id.encode()).hexdigest()[:8]
        out = []
        for f in form.fields:
            m = re.search(r"(\d+) participants" if f.name == "sample_size" else "biobank", document.text)
            value = None if m is None else (float(m.group(1)) if f.name == "sample_size" else "biobank")
            out.append(ExtractionRecord(
                record_id=f"{rid}:{f.name}", paper_id=document.paper_id, document_id=document.document_id,
                form_id=form.form_id, form_version=form.version, field=f.name, value=value,
                status="reported" if m else "not_reported", evidence=evidence.locate(m.group(), document) if m else [],
                confidence=0.9, provenance=prov(self.strategy)))
        return out


def make_extractor(cfg):
    return FormFakeExtractor()
