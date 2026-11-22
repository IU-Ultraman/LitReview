"""Stage 3, retrieval (R9): the full texts of the abstract includes are retrieved, uploaded by
hand, or marked unavailable with a reason; retrieved files are parsed for full-text screening."""
from __future__ import annotations

import shutil
from collections import Counter
from pathlib import Path

from litkit.preparation.parsing import Parser
from litkit.preparation.retrieval import Retriever
from litkit.schemas import Provenance, RetrievalResult

from lit_review import classification as cl
from lit_review import preparation as prep
from lit_review.core.config import Deviation
from lit_review.core.project import Project, audit
from lit_review.stages import protocol
from lit_review.stages.base import Action, StageState
from lit_review.store import append

UPLOAD_TYPES = [".pdf", ".xml", ".html", ".htm"]  # what LitKit's register_upload accepts
REASONS = ["cannot-download", "no-identifier", "withdrawn", "not-in-language", "other"]


def sought(project: Project) -> set[str]:
    """Papers whose full text is needed: the abstract includes."""
    if protocol.current(project) is None:
        return set()
    return cl.with_label(project.data, protocol.STAGE_TASKS["abstract"], "include")


def retrieve(project: Project, retrievers: list[Retriever], *, run_id: str):
    res = prep.retrieve_fulltexts(project.data, retrievers, run_id=run_id, paper_ids=sought(project))
    audit(project, "fulltext retrieve", run_id=run_id, results=len(res.outputs), failures=len(res.failures))
    return res


def upload(project: Project, paper_id: str, path: Path, *, run_id: str) -> RetrievalResult:
    """Copies the file into the project (data/files/) and registers it."""
    if paper_id not in sought(project):
        raise ValueError(f"{paper_id} is not an abstract include")
    if path.suffix.lower() not in UPLOAD_TYPES:
        raise ValueError(f"{path.name}: upload a {', '.join(UPLOAD_TYPES)} file")
    dest = project.data / "files" / f"{paper_id.replace(':', '_').replace('/', '_')}{path.suffix.lower()}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, dest)
    r = prep.upload(project.data, paper_id, dest, run_id=run_id)
    audit(project, "fulltext upload", paper=paper_id, file=str(path))
    return r


def unavailable(project: Project, paper_id: str, reason: str, *, run_id: str, note: str = "") -> RetrievalResult:
    if reason not in REASONS:
        raise ValueError(f"reason must be one of {REASONS}")
    if reason == "other" and not note:
        raise ValueError("reason 'other' needs a note")
    text = f"{reason}: {note}" if note else reason
    prev = prep.retrievals(project.data).get(paper_id)
    if prev is not None and prev.status == "retrieved":
        raise ValueError(f"{paper_id} has a retrieved full text")
    if prev is not None and prev.status == "needs_upload":
        r = prep.mark_unobtainable(project.data, paper_id, run_id=run_id, reason=text)
    else:
        r = RetrievalResult(paper_id=paper_id, status="not_retrieved", attempts=prev.attempts if prev else [],
                            provenance=Provenance(producer="retrieval.unavailable", run_id=run_id),
                            extensions={prep.PIPELINE: {"reason": text}})
        append(project.data / prep.RETRIEVAL, [r])
    audit(project, "fulltext unavailable", paper=paper_id, reason=text)
    return r


def parse(project: Project, parsers: list[Parser], *, run_id: str) -> int:
    n = sum(len(prep.parse_fulltexts(project.data, p, run_id=run_id).outputs) for p in parsers)
    audit(project, "fulltext parse", run_id=run_id, documents=n)
    return n


def counts(project: Project) -> dict[str, int]:
    rs, docs = prep.retrievals(project.data), prep.fulltext_documents(project.data)
    out: Counter = Counter()
    for p in sought(project):
        r = rs.get(p)
        status = "not sought yet" if r is None else r.status
        if r is not None and r.status == "retrieved":
            status = "parsed" if p in docs else "retrieved, not parsed"
        if r is not None and r.status == "not_retrieved":
            status = f"not retrieved ({(prep.not_retrieved_reason(r) or 'no reason').split(':')[0]})"
        out[status] += 1
    return dict(out)


class RetrievalStage:
    name = "retrieval"

    def state(self, project: Project) -> StageState:
        want = sought(project)
        if not want:
            return StageState("blocked", "no abstract includes yet")
        c = counts(project)
        details = [f"sought {len(want):,}: " + ", ".join(f"{k} {v:,}" for k, v in sorted(c.items()))]
        if c.get("not sought yet"):
            return StageState("in-progress", f"{c['not sought yet']:,} full texts not sought yet", [
                Action("litreview fulltext retrieve"),
                Action("litreview fulltext upload <paper> <file>"),
                Action("litreview fulltext unavailable <paper> --reason <reason>", f"reasons: {', '.join(REASONS)}")],
                details=details)
        if c.get("needs_upload"):
            missing = sorted(p for p, r in prep.retrievals(project.data).items()
                             if p in want and r.status == "needs_upload")
            return StageState("waiting-for-people", f"{len(missing):,} full texts need an upload", [
                Action("litreview fulltext upload <paper> <file>"),
                Action("litreview fulltext unavailable <paper> --reason <reason>", f"reasons: {', '.join(REASONS)}")],
                waiting_for=missing[:20], details=details)
        if c.get("retrieved, not parsed"):
            return StageState("in-progress", f"{c['retrieved, not parsed']:,} full texts not parsed",
                              [Action("litreview fulltext parse")], details=details)
        return StageState("done", f"{c.get('parsed', 0):,} full texts ready", details=details)

    def deviations(self, project: Project) -> list[Deviation]:
        rs = prep.retrievals(project.data)
        no_reason = [p for p in sought(project) if p in rs and rs[p].status == "not_retrieved"
                     and not prep.not_retrieved_reason(rs[p])]
        return [Deviation("retrieval", f"{len(no_reason)} not retrieved without a reason", "a reason for each", "R9")] \
            if no_reason else []
