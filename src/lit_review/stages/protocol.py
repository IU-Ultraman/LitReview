"""Stage 0, protocol (R1, R2): protocol.md and the two screening prompts (prompts/abstract.md,
prompts/fulltext.md) are locked before screening; every later change is an amendment with a
reason. Locking saves the screening tasks built from the prompts; a new version changes their
hashes, so earlier decisions and gates become stale. A project made before the prompts has one
criteria.md for both stages instead."""
from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path

from litkit.llm import LLMClient, LLMRequest
from litkit.schemas import ClassificationTask
from pydantic import BaseModel, Field

from lit_review import classification as cl
from lit_review.core.config import Deviation
from lit_review.core.project import CRITERIA_TEMPLATES, PROMPT_TEMPLATES, PROTOCOL_TEMPLATES, Project, audit
from lit_review.stages.base import Action, StageState
from lit_review.store import append, load

VERSIONS = "protocol.jsonl"
STAGE_TASKS = {"abstract": "abstract-screening", "fulltext": "fulltext-screening"}


class ProtocolVersion(BaseModel):
    version: int
    protocol_sha256: str
    criteria_sha256: str  # of the screening files: the two prompts (or criteria.md)
    protocol_text: str
    criteria_text: str  # the screening files, each under a "<!-- file -->" line
    task_hashes: dict[str, str]
    registration: str
    reason: str
    locked_at: str


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def screening_files(project: Project) -> dict[str, str]:
    """file under protocol/ -> its text: the two prompts, or criteria.md in an older project."""
    d = project.protocol_dir
    if (d / "criteria.md").exists() and not any((d / f).exists() for f in cl.PROMPT_FILES.values()):
        return {"criteria.md": (d / "criteria.md").read_text()}
    missing = [f for f in cl.PROMPT_FILES.values() if not (d / f).exists()]
    if missing:
        raise ValueError(f"protocol/{' and protocol/'.join(missing)} not found")
    return {f: (d / f).read_text() for f in cl.PROMPT_FILES.values()}


def _texts(project: Project) -> tuple[str, str]:
    """protocol.md, and the screening files as one text."""
    files = screening_files(project)
    path = project.protocol_dir / "protocol.md"
    return (path.read_text() if path.exists() else "",
            files["criteria.md"] if "criteria.md" in files else
            "\n".join(f"<!-- {name} -->\n{text}" for name, text in files.items()))


def build_tasks(project: Project) -> list[ClassificationTask]:
    """The screening tasks from the prompts (or criteria.md), with the reasons the settings require."""
    files = screening_files(project)
    tasks = (cl.screening_tasks(files["criteria.md"]) if "criteria.md" in files else
             cl.screening_tasks_from_prompts(*(files[f] for f in cl.PROMPT_FILES.values())))
    stages = {t: s for s, t in STAGE_TASKS.items()}
    return [t.model_copy(update={"reasons_required_for": getattr(project.config.stages, stages[t.task_id])
                                 .screening.require_reasons})
            for t in tasks]


# --- the AI drafts the screening prompts from protocol.md --------------------------------

DRAFT_OPERATION = "protocol.prompts"  # its model: [llm.models] "protocol.prompts"


class DraftedPrompts(BaseModel):
    abstract: str = Field(description="the whole of protocol/prompts/abstract.md, in Markdown")
    fulltext: str = Field(description="the whole of protocol/prompts/fulltext.md, in Markdown")


DRAFTING = "prompts/drafting.md"  # under protocol/: the instructions the AI drafts the prompts with

_DRAFTING_NOTE = """<!-- The instructions the AI gets to draft protocol/prompts/abstract.md and fulltext.md from
protocol.md (AI writes the screening prompts). Edit them freely; this note is not sent. Where they stand,
{kind} becomes scoping or systematic, {frame} the eligibility frame (PCC or PICO), and {abstract} and
{fulltext} the templates of the two prompts. Empty this file to go back to the default. -->

"""

DRAFTING_DEFAULT = """You write the two screening prompts of a {kind} review from its protocol. Each prompt is
given whole to a language model that screens one paper at a time: the first sees only the title and
abstract, the second the full text. People will read and edit both before they are locked.

Write each prompt in Markdown, in English, following the template below. Rules that the software checks:
- Every criterion starts a line with its id, a full stop and a short name in capitals, then what it
  requires: "I1. ADULT PATIENTS. ...", "E2. NO EMPIRICAL DATA. ...". Inclusion criteria are I1, I2, ...;
  exclusion criteria E1, E2, ...; checks that only the full text allows are FT1, FT2, ... and appear only
  in the full-text prompt. Sub-points go on the following lines (start them with "-").
- Both prompts have exactly the same inclusion and exclusion ids (I and E); the wording may differ by stage.
- Derive every criterion from the protocol: its question, its eligibility criteria ({frame}), the types of
  sources or study designs, dates and languages. Do not invent requirements the protocol does not state;
  where the protocol is vague, write the criterion as stated and note the ambiguity as a decision rule.
- Title and abstract stage: recall first. Include when every inclusion criterion is plausibly met;
  exclude only on a clear signal, naming the criterion; when the abstract is genuinely ambiguous,
  answer unsure with low confidence.
- Full-text stage: precision first. Every inclusion criterion must be verified in the methods and
  results; exclusions cite the section; a missing section or a genuine close call is unsure.
- End each prompt with 3 to 6 short worked examples, each marked "(hypothetical)": a paper described in
  a sentence or two, the decision and the criterion it turns on. Include at least one exclude and one
  unsure.

The template of each prompt (replace its placeholder text):

=== abstract.md ===
{abstract}
=== fulltext.md ===
{fulltext}"""


def drafting_file(project: Project) -> Path:
    """protocol/prompts/drafting.md, written with the default instructions when missing or empty."""
    path = project.protocol_dir / DRAFTING
    if not path.exists() or not path.read_text().strip():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_DRAFTING_NOTE + DRAFTING_DEFAULT + "\n")
    return path


def drafting_instructions(project: Project) -> str:
    """The drafting instructions of the project, without their <!-- notes -->, placeholders filled."""
    kind = project.config.review.type
    frame = "PCC: population, concept, context" if kind == "scoping" else "PICO: population, intervention, comparator, outcomes"
    text = re.sub(r"<!--.*?-->", "", drafting_file(project).read_text(), flags=re.DOTALL).strip()
    for key, value in (("kind", kind), ("frame", frame), ("abstract", PROMPT_TEMPLATES[kind]["abstract"]),
                       ("fulltext", PROMPT_TEMPLATES[kind]["fulltext"])):
        text = text.replace("{" + key + "}", value)
    return text


def protocol_text(project: Project) -> str:
    """protocol.md, refused while it is still the template (nothing to draft from)."""
    path = project.protocol_dir / "protocol.md"
    text = path.read_text() if path.exists() else ""
    if not text.strip() or text.strip() == PROTOCOL_TEMPLATES[project.config.review.type].strip():
        raise ValueError("write protocol/protocol.md first (the review question and the eligibility criteria): "
                         "the prompts are drafted from it")
    return text


def draft_prompts(project: Project, client: LLMClient) -> list[str]:
    """The AI drafts protocol/prompts/abstract.md and fulltext.md from protocol.md, with the
    instructions of protocol/prompts/drafting.md; the team then reads and edits them before the lock
    (after the lock: then amends it). Earlier versions are kept in protocol/prompts/previous/.
    A draft whose criteria do not check out is sent back once with the problem. Returns the files
    written."""
    kind = project.config.review.type
    messages = [{"role": "system", "content": drafting_instructions(project)},
                {"role": "user", "content": "The protocol:\n\n" + protocol_text(project)}]
    for attempt in (1, 2):
        out = client.complete(LLMRequest(DRAFT_OPERATION, messages, output=DraftedPrompts)).output
        try:
            cl.screening_tasks_from_prompts(out.abstract, out.fulltext)
            break
        except ValueError as e:
            if attempt == 2:
                raise ValueError(f"the AI's draft does not check out ({e}); try again, or write the prompts "
                                 "yourself") from e
            messages += [{"role": "assistant", "content": out.model_dump_json()},
                         {"role": "user", "content": f"The draft does not check out: {e}. Correct it and give "
                                                     "both prompts again."}]
    d, stamp = project.protocol_dir / "prompts", datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    written = []
    for stage, text in (("abstract", out.abstract), ("fulltext", out.fulltext)):
        path = d / f"{stage}.md"
        if path.exists() and path.read_text().strip() != PROMPT_TEMPLATES[kind][stage].strip():
            keep = d / "previous" / f"{stage}-{stamp}.md"
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_text(path.read_text())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.strip() + "\n")
        written.append(f"protocol/prompts/{stage}.md")
    audit(project, "protocol draft-prompts", files=written)
    return written


def prompts_are_templates(project: Project) -> bool:
    kind = project.config.review.type
    d = project.protocol_dir / "prompts"
    return all(not (d / f"{s}.md").exists() or (d / f"{s}.md").read_text().strip() == t.strip()
               for s, t in PROMPT_TEMPLATES[kind].items())


def versions(project: Project) -> list[ProtocolVersion]:
    return load(project.data / VERSIONS, ProtocolVersion)


def current(project: Project) -> ProtocolVersion | None:
    vs = versions(project)
    return vs[-1] if vs else None


def _check_criteria(project: Project, tasks: list[ClassificationTask]) -> None:
    files = screening_files(project)
    templates = {t.strip() for t in CRITERIA_TEMPLATES.values()} | {
        t.strip() for kind in PROMPT_TEMPLATES.values() for t in kind.values()}
    for name, text in files.items():
        if text.strip() in templates:
            raise ValueError(f"protocol/{name} is still the template")
    if "criteria.md" not in files:
        return  # the prompts were checked when the tasks were built
    t = tasks[0]
    if not t.instructions.strip():
        raise ValueError("criteria.md has no '## Question' text")
    if not any(c.kind == "inclusion" for c in t.criteria):
        raise ValueError("criteria.md has no '## Inclusion' criteria")


def _save(project: Project, reason: str) -> ProtocolVersion:
    protocol, criteria = _texts(project)
    tasks = build_tasks(project)
    _check_criteria(project, tasks)
    prev = current(project)
    hashes = {t.task_id: t.hash() for t in tasks}
    if prev and (prev.protocol_sha256, prev.criteria_sha256, prev.task_hashes) == (_sha(protocol), _sha(criteria), hashes):
        raise ValueError(f"nothing changed since protocol v{prev.version}")
    for t in tasks:
        cl.save_task(project.data, t)
    v = ProtocolVersion(version=prev.version + 1 if prev else 1, protocol_sha256=_sha(protocol),
                        criteria_sha256=_sha(criteria), protocol_text=protocol, criteria_text=criteria,
                        task_hashes=hashes, registration=project.config.protocol.registration, reason=reason,
                        locked_at=datetime.now(UTC).isoformat())
    append(project.data / VERSIONS, [v])
    audit(project, "protocol", version=v.version, reason=reason, task_hashes=hashes)
    return v


def lock(project: Project) -> ProtocolVersion:
    if current(project):
        raise ValueError("the protocol is already locked; use `litreview protocol amend --reason ...`")
    return _save(project, "initial version")


def amend(project: Project, reason: str) -> ProtocolVersion:
    if not current(project):
        raise ValueError("the protocol is not locked yet; use `litreview protocol lock`")
    if not reason.strip():
        raise ValueError("an amendment needs a reason")
    return _save(project, reason)


def changed_since_lock(project: Project) -> bool:
    """protocol.md, the screening prompts or the settings behind the tasks differ from the locked
    version (a prompt that no longer builds a task counts as changed)."""
    v = current(project)
    try:
        protocol, criteria = _texts(project)
        hashes = {t.task_id: t.hash() for t in build_tasks(project)}
    except ValueError:
        return True
    return (v.protocol_sha256, v.criteria_sha256, v.task_hashes) != (_sha(protocol), _sha(criteria), hashes)


def task(project: Project, stage: str) -> ClassificationTask:
    """The locked screening task of a stage ("abstract" or "fulltext")."""
    return cl.load_task(project.data, STAGE_TASKS[stage])


class ProtocolStage:
    name = "protocol"

    def state(self, project: Project) -> StageState:
        v = current(project)
        if v is None:
            lock = Action("litreview protocol lock", "screening cannot start before the protocol is locked (R1)")
            old = _screening_names(project) == ["criteria.md"]
            if not old and project.config.protocol.prompts == "ai":
                try:
                    protocol_text(project)
                except ValueError:
                    return StageState("in-progress", "not locked; protocol.md is still the template", [
                        Action("edit protocol/protocol.md", "the review question and eligibility criteria; the AI "
                                                            "drafts the screening prompts from it")])
                draft = Action("litreview protocol draft-prompts", "the AI drafts both screening prompts from "
                                                                   "protocol.md")
                if prompts_are_templates(project):
                    return StageState("in-progress", "not locked; the screening prompts are not written yet", [draft])
                return StageState("in-progress", "not locked: read and edit the AI's prompts, then lock", [
                    Action("edit protocol/prompts/abstract.md and protocol/prompts/fulltext.md"), lock, draft])
            names = [f"protocol/{f}" for f in ["protocol.md", *_screening_names(project)]]
            files = ", ".join(names[:-1]) + " and " + names[-1]
            return StageState("in-progress", "not locked", [Action(f"edit {files}"), lock])
        details = [f"v{x.version} {x.locked_at[:10]}: {x.reason}" for x in versions(project)]
        if changed_since_lock(project):
            return StageState("failed", f"protocol files or settings changed since v{v.version}",
                              [Action('litreview protocol amend --reason "..."', "record the change (R1)")], details=details)
        return StageState("done", f"v{v.version} locked {v.locked_at[:10]}", details=details)

    def deviations(self, project: Project) -> list[Deviation]:
        return []


def _screening_names(project: Project) -> list[str]:
    d = project.protocol_dir
    old = (d / "criteria.md").exists() and not any((d / f).exists() for f in cl.PROMPT_FILES.values())
    return ["criteria.md"] if old else list(cl.PROMPT_FILES.values())
