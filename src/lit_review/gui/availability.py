"""Which actions of a stage can be used now, and why not: the page greys out the others with the
reason. A rule that cannot be worked out (an unexpected error) leaves the action enabled; the
command itself still refuses what it must.

    disabled(project, stage, state) -> {action key: reason}
"""
from __future__ import annotations

from collections.abc import Callable

from lit_review import preparation as prep
from lit_review.core import sampling
from lit_review.core.project import Project
from lit_review.gui import actions as A
from lit_review.stages import extraction, identification, protocol, retrieval
from lit_review.stages.base import StageState

Rules = dict[str, Callable[[], str | None]]  # action key -> the reason it is disabled, or None


def disabled(project: Project, stage: str, state: StageState) -> dict[str, str]:
    kind = project.config.review.type
    keys = [a.key for a in A.for_stage(stage, kind) if a.command]  # files to open are always there
    if state.status == "blocked" and stage != "protocol":
        return dict.fromkeys(keys, f"Not yet: {state.message}.")
    rules: Rules = {"import": lambda: None if any(project.inbox.glob("*.csv")) else
                    "sheets/inbox is empty: put the filled sheets there first."}
    builder = {"protocol": _protocol, "identification": _identification, "abstract": _screening,
               "fulltext": _screening, "retrieval": _retrieval, "extraction": _extraction}.get(stage, _judged)
    try:
        rules |= builder(project, stage)
    except Exception:  # noqa: BLE001 (the stage could not be read: leave its actions enabled)
        return {}
    out = {}
    for key in keys:
        rule = rules.get(key)
        try:
            reason = rule() if rule else None
        except Exception:  # noqa: BLE001
            reason = None
        if reason:
            out[key] = reason
    return out


def _protocol(project: Project, _: str) -> Rules:
    locked = protocol.current(project) is not None

    def draft():
        if project.config.protocol.prompts != "ai":
            return "Review settings: the screening prompts are written by hand (manual)."
        try:
            protocol.protocol_text(project)
        except ValueError:
            return "Write protocol.md first: the AI drafts the prompts from it."
        return None
    return {"protocol-draft-prompts": draft,
            "protocol-lock": lambda: "Locked already: change it with Amend." if locked else None,
            "protocol-amend": lambda: ("Not locked yet." if not locked else
                                       None if protocol.changed_since_lock(project) else
                                       "Nothing changed since the lock: edit the protocol or prompts first.")}


def _identification(project: Project, _: str) -> Rules:
    searches = prep.searches(project.data)
    started = identification.screening_started(project)
    return {
        "search-add": lambda: None if A.exports_to_import(project) else
        "Put an export in the searches folder first.",
        "dedup": lambda: ("No search yet." if not searches else
                          "Up to date." if identification.dedup_current(project) else None),
        "search-strategy": lambda: None if identification.without_strategy(project) else
        "Every search has its strategy.",
        "search-withdraw": lambda: ("No search yet." if not searches else
                                    "Screening has started: searches can no longer be withdrawn." if started else None),
    }


def _screening(project: Project, stage: str) -> Rules:
    from lit_review.stages.screening import ScreeningStage
    st = ScreeningStage(stage)
    cal = st.calibration(project)
    cal_open = bool(cal.rounds) and not cal.rounds[-1].complete
    val = st.validation(project, cal)
    val_open = bool(val.rounds) and not all(r.complete for r in val.rounds)
    required = st.settings(project).validation.required
    ds, pop = st.decisions(project), st.population(project)
    used = {p for x in sampling.samples(project, stage) for p in x.paper_ids}
    none_left = "Every record has been drawn into a sample: no papers left to draw." \
        if not set(pop) - used else None
    s = stage
    return {
        f"calibrate-{s}": lambda: ("A round is waiting for its sheets: import them, or withdraw the round." if cal_open
                                   else "Calibration has passed." if cal.passed else none_left),
        f"calibrate-withdraw-{s}": lambda: None if cal_open else "No unfinished calibration round.",
        f"validate-new-{s}": lambda: ("Calibration has not passed yet." if not cal.passed else
                                      "There is a validation set already." if val.rounds else none_left),
        f"validate-withdraw-{s}": lambda: None if val_open else "No unfinished validation set.",
        f"validate-ai-{s}": lambda: ("Calibration has not passed yet." if not cal.passed else
                                     "No validation set yet." if not val.rounds else
                                     "The validation set is waiting for its sheets." if val_open else None),
        f"screen-run-{s}": lambda: ("Calibration has not passed yet." if not cal.passed else
                                    "Validation is required (Review settings) and has not passed." if required
                                    and not val.passed else
                                    "Every record has an AI decision." if all(p in ds for p in pop) else None),
        f"screen-export-{s}": lambda: None if st._to_assign(project) else "No AI decision needs a person now.",
        f"adjudicate-{s}": lambda: None if st._to_adjudicate(project) else "No disagreement to send.",
        f"sheet-withdraw-{s}": lambda: None if A.sheets_to_withdraw(project, s) else "No sheet is out.",
    }


def _retrieval(project: Project, _: str) -> Rules:
    c = retrieval.counts(project)
    missing = bool(A.papers_without_fulltext(project))
    files = [f for f in project.fulltexts.glob("*") if f.suffix.lower() in retrieval.UPLOAD_TYPES] \
        if project.fulltexts.is_dir() else []
    return {
        "fulltext-retrieve": lambda: None if c.get("not sought yet") else "Every full text has been sought.",
        "fulltext-list": lambda: None if missing else "Every full text is in.",
        "fulltext-upload-folder": lambda: ("Every full text is in." if not missing else
                                           None if files else "Put the PDFs in the fulltexts folder first."),
        "fulltext-unavailable": lambda: None if missing else "Every full text is in.",
        "fulltext-parse": lambda: None if c.get("retrieved, not parsed") else "Nothing new to parse.",
    }


def _extraction(project: Project, _: str) -> Rules:
    f = extraction.form(project)
    form_ok = f is not None and not extraction.form_changed(project)
    rounds = extraction.pilots(project)
    last = extraction.evaluate_pilot(project, rounds[-1]) if rounds and form_ok else None
    pilot_open = last is not None and not last.complete
    passed = form_ok and not extraction.gate_problems(project)
    ai = extraction.ai_records(project) if form_ok else {}
    pop = extraction.population(project)
    missing = form_ok and any(not any((p, x.name) in ai for x in f.fields) for p in pop)
    no_form = "Confirm the form first."
    max_rounds = project.config.stages.extraction.pilot.max_rounds
    return {
        "form-confirm": lambda: "Confirmed: edit the form to change it." if form_ok else None,
        "pilot-new": lambda: (no_form if not form_ok else
                              "A pilot round is waiting for its sheets: import them, or withdraw it." if pilot_open
                              else "The pilot has passed." if passed else
                              f"{max_rounds} pilot rounds failed: make the form clearer and confirm it again (a new "
                              "version starts the pilot again)." if len(rounds) >= max_rounds else None),
        "pilot-withdraw": lambda: None if pilot_open else "No unfinished pilot round.",
        "pilot-ai": lambda: (no_form if not form_ok else "No pilot round yet." if last is None else
                             None if last.missing_ai else "The AI has done the pilot papers."),
        "extract-run": lambda: (no_form if not form_ok else "The pilot has not passed yet." if not passed else
                                None if missing else "Every included paper has AI records."),
        "extract-export": lambda: (None if [r for r in extraction.to_verify(project)
                                            if r.record_id not in extraction._on_sheets(project, "verification")]
                                   else "No AI record to send for checking."),
        "extract-adjudicate": lambda: None if extraction._to_adjudicate(project) else "No disagreement to send.",
        "sheet-withdraw-extraction": lambda: None if A.sheets_to_withdraw(project, "extraction") else "No sheet is out.",
    }


def _judged(project: Project, stage: str) -> Rules:
    from lit_review.cli import _judged as judged_stage
    s = judged_stage(stage)
    cmd = s.command
    return {
        f"{cmd}-export": lambda: (f"Not yet: {st.message}." if (st := s.ready(project)) is not None
                                  and st.status != "in-progress" else None),
        f"{cmd}-adjudicate": lambda: None if s._disputed(project) else "No disagreement to send.",
        f"sheet-withdraw-{stage}": lambda: None if A.sheets_to_withdraw(project, stage) else "No sheet is out.",
    }
