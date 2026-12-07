"""LitKit module 2, classification: any task that puts papers into categories, e.g.
relevance screening (include / exclude), study type (RCT, cohort, review, ...) or topic.
Each task is a LitKit `ClassificationTask` saved under its task_id; its input is either the
abstract (search record) or the parsed full text. Decisions are reviewed and finalized per task.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from litkit.classification import Classifier, classify
from litkit.results import StepResult
from litkit.review import create_review_items, finalize_classification
from litkit.schemas import (
    Classification,
    ClassificationTask,
    Criterion,
    Document,
    FinalClassification,
    Provenance,
)

from lit_review import review
from lit_review.preparation import fulltext_documents, papers
from lit_review.store import latest, load, save, write

TASKS = "tasks.json"


def _task_dir(task_id: str) -> str:
    """task_id names a folder: letters, digits, '-' and '_' only."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", task_id):
        raise ValueError(f"task_id {task_id!r}: use letters, digits, '-' and '_' only")
    return f"classification/{task_id}"


def decisions_file(task_id: str) -> str:
    return f"{_task_dir(task_id)}/decisions.jsonl"


def final_file(task_id: str) -> str:
    return f"{_task_dir(task_id)}/final.jsonl"


# --- tasks ---------------------------------------------------------------------


def screening_tasks(text: str) -> list[ClassificationTask]:
    """Preset for relevance screening (e.g. a systematic or scoping review) from criteria.md:
    '## Question' (free text), '## Inclusion' and '## Exclusion' (one criterion per line,
    '- ' or '1. '; they become I1.., E1..), and optionally '## Full-text exclusion' (FT1..,
    checks that need the full text; full-text task only). Gives "abstract-screening" and
    "fulltext-screening" (full-text exclusions must cite criteria)."""
    sections: dict[str, list[str]] = defaultdict(list)
    current = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip().lower()
        elif current and line.strip():
            sections[current].append(line.strip())

    def criteria(name: str, prefix: str, kind: str | None = None) -> list[Criterion]:
        return [Criterion(id=f"{prefix}{i}", kind=kind or name, text=re.sub(r"^(\d+\.|-)\s*", "", t))
                for i, t in enumerate(sections[name], start=1)]

    common = {"instructions": "\n".join(sections["question"]), "labels": ["include", "exclude", "unsure"],
              "abstain_label": "unsure"}
    both = criteria("inclusion", "I") + criteria("exclusion", "E")
    fulltext_only = criteria("full-text exclusion", "FT", "exclusion")
    return [ClassificationTask(task_id="abstract-screening", input="abstract", criteria=both, **common),
            ClassificationTask(task_id="fulltext-screening", input="fulltext", reasons_required_for=["exclude"],
                               criteria=both + fulltext_only, **common)]


PROMPT_FILES = {"abstract": "prompts/abstract.md", "fulltext": "prompts/fulltext.md"}  # under protocol/
# a criterion starts a line: "I1. ...", "- **E2. ...**", "**FT3. ...**" (sub-items such as "I2a." do not)
CRITERION = re.compile(r"^[\s>*-]*\**\s*(I|E|FT)(\d+)\.\s*\**\s*(.*)$")


def prompt_criteria(text: str) -> list[Criterion]:
    """The criteria a screening prompt defines, in order: each I<n> / E<n> / FT<n> that starts a
    line, its text the rest of that line (the details below it stay in the prompt)."""
    out: dict[str, Criterion] = {}
    for line in text.splitlines():
        if m := CRITERION.match(line):
            prefix, n, rest = m.groups()
            cid = f"{prefix}{n}"
            if cid not in out:
                kind = "inclusion" if prefix == "I" else "exclusion"
                out[cid] = Criterion(id=cid, kind=kind, text=re.sub(r"\*\*", "", rest).strip(" —-") or cid)
    return list(out.values())


def screening_tasks_from_prompts(abstract: str, fulltext: str) -> list[ClassificationTask]:
    """The two screening tasks from their prompts (protocol/prompts/abstract.md and fulltext.md):
    each prompt is given to the model whole, and the criteria it defines are the ids decisions
    cite. Both stages screen against the same inclusion and exclusion criteria (the same ids, the
    wording may differ by stage); full-text exclusions (FT<n>) belong to the full-text prompt.
    ValueError when they do not."""
    a, f = prompt_criteria(abstract), prompt_criteria(fulltext)
    ids = lambda cs, p: [c.id for c in cs if re.fullmatch(rf"{p}\d+", c.id)]
    problems = []
    for name, cs in (("abstract", a), ("fulltext", f)):
        if not ids(cs, "I"):
            problems.append(f"prompts/{name}.md defines no inclusion criterion (a line starting I1.)")
    if ids(a, "FT"):
        problems.append(f"prompts/abstract.md defines full-text exclusions ({', '.join(ids(a, 'FT'))}): they "
                        "belong to prompts/fulltext.md")
    for p, what in (("I", "inclusion"), ("E", "exclusion")):
        if set(ids(a, p)) != set(ids(f, p)):
            problems.append(f"the {what} criteria differ: prompts/abstract.md has {', '.join(ids(a, p)) or 'none'}, "
                            f"prompts/fulltext.md has {', '.join(ids(f, p)) or 'none'}")
    if problems:
        raise ValueError("; ".join(problems))
    common = {"labels": ["include", "exclude", "unsure"], "abstain_label": "unsure"}
    return [ClassificationTask(task_id="abstract-screening", input="abstract", instructions=abstract.strip(),
                               criteria=a, **common),
            ClassificationTask(task_id="fulltext-screening", input="fulltext", instructions=fulltext.strip(),
                               reasons_required_for=["exclude"], criteria=f, **common)]


def tasks(data: Path) -> dict[str, ClassificationTask]:
    path = data / TASKS
    raw = json.loads(path.read_text()) if path.exists() else {}
    return {k: ClassificationTask.model_validate(v) for k, v in raw.items()}


def save_task(data: Path, task: ClassificationTask) -> None:
    """Adds or replaces a task. Replacing it changes its hash: earlier decisions become stale."""
    _task_dir(task.task_id)
    all_tasks = tasks(data) | {task.task_id: task}
    data.mkdir(parents=True, exist_ok=True)
    (data / TASKS).write_text(json.dumps({k: t.model_dump(mode="json") for k, t in all_tasks.items()}, indent=2))


def load_task(data: Path, task_id: str) -> ClassificationTask:
    return tasks(data)[task_id]


# --- decisions -----------------------------------------------------------------


def decisions(data: Path, task_id: str) -> list[Classification]:
    """Latest decision per paper under the current task version."""
    h = load_task(data, task_id).hash()
    current = [d for d in load(data / decisions_file(task_id), Classification) if d.task_hash == h]
    return list(latest(current, lambda d: d.paper_id).values())


PEOPLE = "people"  # source_decision_id prefix of a final decision made by people alone (no AI decision)


def finals(data: Path, task_id: str) -> list[FinalClassification]:
    """Final decisions made from the current decisions, or by people alone under the current
    task version (stale ones no longer count)."""
    current = {d.decision_id for d in decisions(data, task_id)}
    people = f"{PEOPLE}:{load_task(data, task_id).hash()}:"
    return [f for f in load(data / final_file(task_id), FinalClassification)
            if f.source_decision_id in current or f.source_decision_id.startswith(people)]


def with_label(data: Path, task_id: str, label: str) -> set[str]:
    """Ids of the papers whose final decision has this label, e.g. ("abstract-screening", "include")."""
    return {f.paper_id for f in finals(data, task_id) if label in f.labels}


def classify_papers(data: Path, task_id: str, classifier: Classifier, *, run_id: str,
                    paper_ids: set[str] | None = None, limit: int | None = None,
                    redo: bool = False) -> StepResult[Classification]:
    """Classifies the given papers (default: all) that have no current decision on their
    current document (redo: also those that have one, e.g. with another classifier). An
    abstract task reads the search record (`Document.from_abstract`); a full-text task only
    papers with a parsed full text. A revised abstract or a re-parsed full text is classified
    again."""
    task = load_task(data, task_id)
    ps = [p for p in papers(data) if paper_ids is None or p.paper_id in paper_ids]
    if task.input == "abstract":
        prov = Provenance(producer="search-record", run_id=run_id)
        docs: dict[str, Document] = {p.paper_id: Document.from_abstract(p, prov) for p in ps}
    else:
        full = fulltext_documents(data)
        docs = {p.paper_id: full[p.paper_id] for p in ps if p.paper_id in full}
    # done: a current decision on the paper's current document, or made from metadata alone
    # (document_id None, e.g. from PubMed publication types)
    done = set() if redo else {d.paper_id for d in decisions(data, task_id) if d.paper_id in docs
                               and d.document_id in (None, docs[d.paper_id].document_id)}
    todo = [p for p in ps if p.paper_id in docs and p.paper_id not in done][:limit]
    return save(data, classify(todo, task, classifier, run_id=run_id, documents=docs), decisions_file(task_id))


# --- review --------------------------------------------------------------------


def _describe(d: Classification) -> str:
    out = f"{', '.join(d.labels)} (confidence {d.confidence}) {d.failed_criteria or ''} {d.rationale}"
    return " ".join([out, *(f'"{e.text}"' for e in d.evidence)])


def export_review(data: Path, task_id: str, path: Path, threshold: float = 0.8) -> int:
    """Writes a sheet of the decisions that need a person (abstain label, low or no
    confidence); returns the number of rows."""
    ds = decisions(data, task_id)
    items = create_review_items(ds, load_task(data, task_id), threshold)
    review.write_sheet(path, items, {d.decision_id: _describe(d) for d in ds})
    return len(items)


def finalize_task(data: Path, task_id: str, *, run_id: str, threshold: float = 0.8) -> list[FinalClassification]:
    """Final labels for every decision that is no longer pending; pending ones wait for the next run."""
    task, js = load_task(data, task_id), review.judgments_by_target(data)
    out = []
    for d in decisions(data, task_id):
        humans, adj = js.get(d.decision_id, ([], None))
        if f := finalize_classification(d, humans, adj, task, threshold, run_id):
            out.append(f)
    write(data / final_file(task_id), out)
    return out
