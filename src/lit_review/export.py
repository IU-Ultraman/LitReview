"""`litreview export`: the whole review, start to end, as plain files in results/ (one numbered
folder per PRISMA step, CSV tables of every intermediate result, and an index README.md).
Everything is computed from data/ each time; results/ is rewritten and never read back."""
from __future__ import annotations

import csv
import json
import math
import shutil
from collections import Counter
from pathlib import Path

from lit_review import classification as cl
from lit_review import preparation as prep
from lit_review import reports
from lit_review.core.project import Project, audit_entries
from lit_review.reports import prisma
from lit_review.stages import extraction, identification, protocol, retrieval
from lit_review.stages.screening import ScreeningStage
from lit_review.workflow import status

RESULTS = "results"


def _csv(path: Path, header: list[str], rows) -> int:
    rows = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return len(rows)


def _j(xs) -> str:
    return "; ".join(str(x) for x in xs)


def _num(x: float | None) -> str:
    return "" if x is None or math.isnan(x) else f"{x:.3f}"


class _Out:
    """Files written, with a one-line description each, for the index."""

    def __init__(self, root: Path, project: Project | None = None):
        self.root, self.lines, self.project = root, [], project

    def table(self, rel: str, what: str, header: list[str], rows) -> int:
        k = _csv(self.root / rel, header, rows)
        self.lines.append((rel, f"{what} ({k:,} rows)"))
        return k

    def copy(self, src: Path, rel: str, what: str) -> None:
        if src.exists():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, self.root / rel)
            self.lines.append((rel, what))


def _protocol(p: Project, o: _Out) -> None:
    d = "00-protocol"
    o.copy(p.root / "review.toml", f"{d}/review.toml", "settings (only what differs from the defaults)")
    for name in ("protocol.md", "prompts/abstract.md", "prompts/fulltext.md", "criteria.md", "extraction_form.md"):
        o.copy(p.protocol_dir / name, f"{d}/{name}", "as written by the team")
    o.table(f"{d}/versions.csv", "protocol locks and amendments",
            ["version", "locked_at", "reason", "registration", "protocol_sha256", "criteria_sha256"],
            ([v.version, v.locked_at, v.reason, v.registration, v.protocol_sha256, v.criteria_sha256]
             for v in protocol.versions(p)))


def _identification(p: Project, o: _Out) -> None:
    d = "01-identification"
    ss = prep.searches(p.data)
    o.table(f"{d}/searches.csv", "one row per search (PRISMA items 6-7): how it was run (API, export, other method)",
            ["round", "source", "how", "run_at", "date_from", "date_to", "records", "n_results", "query"],
            ([prep.search_round(r), r.run.source, prep.how_found(r), r.run.run_at, r.run.date_from or "",
              r.run.date_to or "", len(r.papers), r.run.n_results, r.run.query] for r in ss))
    o.table(f"{d}/records_identified.csv", "every record as exported, before deduplication",
            ["round", "source", "paper_id", "title", "year", "doi", "pmid"],
            ([prep.search_round(r), r.run.source, x.paper_id, x.title, x.year or "", x.doi or "", x.pmid or ""]
             for r in ss for x in r.papers))


def _dedup(p: Project, o: _Out, rounds: dict[str, int]) -> None:
    d = "02-deduplication"
    res = prep.dedup_result(p.data)
    if res is None:
        return
    titles = {x.paper_id: x.title for r in prep.searches(p.data) for x in r.papers}
    o.table(f"{d}/duplicates_removed.csv", "each removed record and the record it was merged into",
            ["kept_id", "removed_id", "kept_title", "removed_title"],
            ([k, r, titles.get(k, ""), titles.get(r, "")] for k, rs in sorted(res.merged.items()) for r in rs))
    o.table(f"{d}/unique_records.csv", "records after deduplication: the records screened",
            ["paper_id", "round", "source", "title", "authors", "year", "journal", "doi", "pmid"],
            ([x.paper_id, rounds.get(x.paper_id, 1), x.source or "", x.title, _j(x.authors[:10]), x.year or "",
              x.journal or "", x.doi or "", x.pmid or ""] for x in prep.papers(p.data)))


def _screening(p: Project, o: _Out, st: ScreeningStage, d: str, titles: dict[str, str]) -> None:
    cal = st.calibration(p)
    o.table(f"{d}/1-calibration_rounds.csv", "agreement between the reviewers per calibration round (JBI)",
            ["round", "papers", "pair", "kappa", "agreement", "unresolved", "failed"],
            ([r.round, r.n, pair, _num(a.kappa), _num(a.agreement), len(r.unresolved), _j(r.failed)]
             for r in cal.rounds for pair, a in (r.pairs.items() or [("", None)]) if a)
            if cal.rounds else [])
    val = st.validation(p, cal)
    rows = []
    for r in [*cal.rounds, *val.rounds]:
        for pid in sorted({q for labs in r.reviewer_labels.values() for q in labs} | set(r.unresolved)):
            rows.append([r.sample_id, pid, titles.get(pid, ""),
                         *[_j(f"{rv}={labs.get(pid, '')}" for rv, labs in sorted(r.reviewer_labels.items()))],
                         r.consensus.get(pid, ""), "yes" if pid in r.unresolved else ""])
    o.table(f"{d}/2-sample_decisions.csv", "calibration and validation papers: each reviewer, the consensus",
            ["sample", "paper_id", "title", "reviewers", "consensus", "unresolved"], rows)
    decisions = st.decisions(p)
    if val.ai is not None or val.gold:
        o.table(f"{d}/3-validation_ai_vs_consensus.csv", "the AI against the human consensus (validation gate)",
                ["paper_id", "consensus", "ai_label", "agree"],
                ([pid, g, decisions[pid].labels[0] if pid in decisions else "",
                  "yes" if pid in decisions and decisions[pid].labels[0] == g else "no"]
                 for pid, g in sorted(val.gold.items())))
        if val.ai is not None:
            a = val.ai
            o.table(f"{d}/3-validation_summary.csv", "validation result",
                    ["n", "kappa", "agreement", "sensitivity", "specificity", "passed", "classifier"],
                    [[a.n, _num(a.kappa), _num(a.agreement), _num(a.sensitivity), _num(a.specificity),
                      val.passed, val.signature or ""]])
    o.table(f"{d}/4-ai_runs.csv", "each AI run (validation or full), with the classifier used",
            ["run_id", "kind", "papers", "forced", "at", "classifier"],
            ([r.run_id, r.kind, r.n, r.forced, r.at, r.signature] for r in st.ai_runs(p)))
    o.table(f"{d}/5-ai_decisions.csv", "the AI decision per paper",
            ["paper_id", "title", "label", "confidence", "failed_criteria", "leaning", "rationale", "run_id"],
            ([pid, titles.get(pid, ""), x.labels[0], _num(x.confidence), _j(x.failed_criteria),
              x.extensions.get("lit-review", {}).get("leaning", ""), x.rationale, x.provenance.run_id]
             for pid, x in sorted(decisions.items())))
    o.table(f"{d}/6-human_judgments.csv", "every human judgment of this stage (screening, checks, adjudication)",
            ["paper_id", "reviewer", "role", "purpose", "sample", "decision", "failed_criteria", "saw_ai", "notes"],
            ([h.paper_id, h.reviewer, h.extensions.get("lit-review", {}).get("role", "reviewer"), h.purpose,
              h.extensions.get("lit-review", {}).get("sample_id", ""),
              h.value if isinstance(h.value, str) else _j(h.value or []), _j(h.failed_criteria),
              h.saw_model_output, h.notes] for h in st.judgments(p)))
    finals = st.finals(p)
    o.table(f"{d}/7-final_decisions.csv", "the final decision per paper and who made it",
            ["paper_id", "title", "decision", "basis", "failed_criteria"],
            ([x.paper_id, titles.get(x.paper_id, ""), x.labels[0], x.basis, _j(x.failed_criteria)] for x in finals))
    done = {x.paper_id for x in finals}
    o.table(f"{d}/8-waiting.csv", "papers without a final decision yet",
            ["paper_id", "title", "ai_label"],
            ([pid, titles.get(pid, ""), decisions[pid].labels[0] if pid in decisions else ""]
             for pid in st.population(p) if pid not in done))
    task = protocol.task(p, st.name)
    crit = {c.id: c.text for c in task.criteria}
    reasons = Counter(c for x in finals if x.labels == ["exclude"] for c in (x.failed_criteria or ["(none)"]))
    o.table(f"{d}/9-exclusion_reasons.csv", "excluded papers per criterion cited (a paper may cite several)",
            ["criterion", "papers", "text"], ([c, k, crit.get(c, "")] for c, k in reasons.most_common()))


def _retrieval(p: Project, o: _Out, titles: dict[str, str]) -> None:
    d = "04-fulltext-retrieval"
    rs, docs = prep.retrievals(p.data), prep.fulltext_documents(p.data)
    o.table(f"{d}/retrieval.csv", "every full text sought: status, source, reason if not retrieved, parsed",
            ["paper_id", "title", "status", "source", "reason", "file", "parsed"],
            ([pid, titles.get(pid, ""), rs[pid].status if pid in rs else "not sought yet",
              (rs[pid].source or "") if pid in rs else "", prep.not_retrieved_reason(rs[pid]) if pid in rs else "",
              next((a.path for a in rs[pid].artifacts if a.role == "main"), "") if pid in rs else "",
              "yes" if pid in docs else "no"] for pid in sorted(retrieval.sought(p))))


def _extraction(p: Project, o: _Out, titles: dict[str, str]) -> None:
    d = "06-extraction"
    form = extraction.form(p)
    if form is None:
        return
    o.table(f"{d}/1-form.csv", f"the charting form, version {form.version}", ["field", "type", "categories", "description"],
            ([f.name, f.type, _j(f.categories or []), f.description] for f in form.fields))
    for s in extraction.pilots(p, current=False):
        r = extraction.evaluate_pilot(p, s)
        o.table(f"{d}/2-pilot_{s.round}.csv", f"pilot round {s.round}: agreement per field",
                ["field", "papers", "reviewers_agree", "ai_agrees"],
                ([x.field, x.n, _num(x.human), _num(x.ai)] for x in r.fields))
    ai = extraction.ai_records(p)
    o.table(f"{d}/3-ai_records.csv", "every AI value with its confidence and quote",
            ["paper_id", "field", "value", "confidence", "quote", "record_id"],
            ([pid, f, extraction.show(r.value), _num(r.confidence),
              r.extensions.get("lit-review", {}).get("quote", ""), r.record_id] for (pid, f), r in sorted(ai.items())))
    by_record = {r.record_id: r for r in ai.values()}
    rows = []
    for t, (h, a) in sorted(extraction.corrections(p).items()):
        r = by_record.get(t)
        for x in (h, a):
            if x is not None:
                rows.append([x.paper_id, r.field if r else "", x.reviewer,
                             x.extensions.get("lit-review", {}).get("role", "reviewer"), x.action,
                             extraction.show(r.value) if r else "",
                             extraction.show(x.value) if x.action == "correct" else "", x.notes])
    o.table(f"{d}/4-verification.csv", "the people's checks of AI values: accepted, or corrected to a value",
            ["paper_id", "field", "reviewer", "role", "action", "ai_value", "corrected_value", "notes"], rows)
    fs = extraction.finals(p)
    o.table(f"{d}/5-final_values.csv", "the final value per study and field, and its basis",
            ["paper_id", "field", "value", "result", "basis"],
            ([x.paper_id, by_record[x.target_id].field, extraction.show(x.value), x.result, x.basis] for x in fs))
    done = {x.paper_id for x in fs}
    o.table(f"{d}/6-waiting.csv", "included studies with no final value yet",
            ["paper_id", "title", "ai_records"],
            ([pid, titles.get(pid, ""), sum(1 for (q, _) in ai if q == pid)]
             for pid in extraction.population(p) if pid not in done))
    extraction.write_finals(p)
    o.copy(p.data / extraction.TABLE, f"{d}/7-data_table.csv", "the charted data: one row per study, one column per field")


def _synthesis(p: Project, o: _Out) -> None:
    from lit_review import synthesis as sy
    d = "10-synthesis"
    head, rows = sy.characteristics(p, [])
    o.table(f"{d}/characteristics.csv", "one row per included source: bibliographic details and every charted "
            "field (PRISMA-ScR 18, 20; empty = awaiting a person, NR = not reported)", head, rows)
    ss = sy.summaries(p)
    o.table(f"{d}/summary.csv", "per field and value: sources and % of the sources with a final value (PRISMA-ScR 21)",
            ["field", "type", "value", "sources", "percent", "of"],
            [r for s in ss if s.counts for r in
             [*([s.field, s.type, v, k, f"{k / s.final:.1%}", s.final] for v, k in s.counts),
              [s.field, s.type, "not reported", s.final - s.reported, f"{(s.final - s.reported) / s.final:.1%}",
               s.final], *([[s.field, s.type, "awaiting a person", s.awaiting, "", ""]] if s.awaiting else [])]])
    o.table(f"{d}/numbers.csv", "numeric fields: median, quartiles and range of the reported values",
            ["field", "reported", "of", "median", "q1", "q3", "min", "max"],
            ([s.field, s.reported, s.final, *(s.stats[k] for k in ("median", "q1", "q3", "min", "max"))]
             for s in ss if s.stats))
    o.table(f"{d}/reporting.csv", "every field: sources reporting it, not reporting it, awaiting a person",
            ["field", "type", "reported", "not_reported", "awaiting"],
            ([s.field, s.type, s.reported, s.final - s.reported, s.awaiting] for s in ss))
    o.table(f"{d}/years.csv", "included sources by year of publication", ["year", "sources"], sy.years(p))
    (p.root / RESULTS / d / "results_draft.txt").write_text(sy.results_text(p) + "\n", encoding="utf-8")
    o.lines.append((f"{d}/results_draft.txt", "a first draft of the Results paragraph (check before use)"))


def _judged(o: _Out, d: str, stage) -> None:
    o.table(f"{d}/judgments.csv", "every judgement: reviewers independently, then the adjudicator",
            ["unit", "item", "reviewer", "role", "value", "notes", "sheet"],
            ([j.unit, j.target, j.reviewer, j.role, j.value, j.notes, j.sheet] for j in stage.judgments(o.project)))


def _appraisal(p: Project, o: _Out) -> None:
    from lit_review.stages.appraisal import AppraisalStage, tool
    st = AppraisalStage()
    if st.ready(p) is not None:
        return
    d, ds = "11-appraisal", tool(p)
    o.table(f"{d}/tool.csv", "the appraisal tool: domains, questions, judgements (best to worst)",
            ["domain", "question", "judgements"], ([x.name, x.question, " | ".join(x.judgements)] for x in ds))
    _judged(o, d, st)
    o.table(f"{d}/table.csv", "final judgement per study and domain, and overall (worst domain); empty = awaiting",
            ["paper_id", *[x.name for x in ds], "overall"],
            ([pid, *(r[x.name] or "" for x in ds), r["overall"] or ""] for pid, r in st.table(p).items()))


def _meta(p: Project, o: _Out) -> None:
    from lit_review import meta
    from lit_review.stages.effects import CertaintyStage, EffectsStage, analyses
    if CertaintyStage().ready(p) is not None:
        return
    d, an = "12-meta-analysis", analyses(p)
    _judged(o, d + "/effects", EffectsStage())
    _judged(o, d + "/certainty", CertaintyStage())
    o.table(f"{d}/study_effects.csv", "each study's effect per outcome (analysis scale: log for ratios) and 95% CI",
            ["outcome", "measure", "paper_id", "effect", "ci_low", "ci_high", "variance", "participants"],
            ([a.outcome.name, a.outcome.measure, e.study, meta.back(a.outcome.measure, e.y),
              meta.back(a.outcome.measure, e.y - meta.Z95 * e.v ** 0.5),
              meta.back(a.outcome.measure, e.y + meta.Z95 * e.v ** 0.5), e.v, e.n or ""]
             for a in an for e in a.effects))
    o.table(f"{d}/summary_of_findings.csv", "per outcome: studies, pooled effects, heterogeneity, Egger, GRADE",
            ["outcome", "measure", "design", "studies", "participants", "fixed", "fixed_low", "fixed_high", "random",
             "random_low", "random_high", "p", "q", "p_q", "tau2", "i2", "egger_intercept", "egger_p", "certainty",
             "not_reported", "awaiting"],
            ([a.outcome.name, a.outcome.measure, a.outcome.design, len(a.effects), sum(e.n or 0 for e in a.effects),
              *((meta.back(a.outcome.measure, x) for x in (*a.pooled.fixed, *a.pooled.random)) if a.pooled
                else [""] * 6),
              *((a.pooled.p_random, a.pooled.q, a.pooled.p_q, a.pooled.tau2, a.pooled.i2) if a.pooled else [""] * 5),
              *(a.egger or ("", "")), a.certainty or "awaiting", len(a.not_reported), len(a.awaiting)] for a in an))
    o.table(f"{d}/grade.csv", "GRADE judgements per outcome and domain (final)", ["outcome", "domain", "judgement"],
            ([a.outcome.name, k, v] for a in an for k, v in a.grade.items()))


def _prisma(p: Project, o: _Out) -> list[str]:
    d = "07-prisma"
    f = prisma.flow(p)
    lines = [f"{phase}: {' | '.join(left)}" + (f"  ->  {' | '.join(right)}" if right else "")
             for phase, left, right in prisma.boxes(f, p.config.review.type == "scoping")]
    o.table(f"{d}/flow.csv", "the numbers in the PRISMA flow diagram",
            ["phase", "box", "right_box"],
            ([phase, " | ".join(left), " | ".join(right)] for phase, left, right in
             prisma.boxes(f, p.config.review.type == "scoping")))
    if not f.final:
        lines.append("NOT FINAL: records still wait for a decision")
    return lines


def export(project: Project) -> Path:
    """Writes results/ from the current data; returns its path."""
    p = project
    out = p.root / RESULTS
    if out.exists():
        shutil.rmtree(out)
    o = _Out(out, p)
    rounds = identification.first_round(p)
    titles = {x.paper_id: x.title for x in prep.papers(p.data)}
    _protocol(p, o)
    _identification(p, o)
    _dedup(p, o, rounds)
    if protocol.current(p) is not None and cl.tasks(p.data):
        _screening(p, o, ScreeningStage("abstract"), "03-abstract-screening", titles)
        _retrieval(p, o, titles)
        _screening(p, o, ScreeningStage("fulltext"), "05-fulltext-screening", titles)
        _extraction(p, o, titles)
    if extraction.form(p) is not None:
        _synthesis(p, o)
    _appraisal(p, o)
    _meta(p, o)
    flow = _prisma(p, o)
    from lit_review.reports import figures
    for path in figures.save(p, out / "figures"):
        if path.suffix == ".pdf":
            o.lines.append((f"figures/{path.stem}.pdf|png|svg", "figure for the manuscript (PDF vector, PNG 300 dpi, SVG)"))
    for path in reports.write(p):
        o.copy(path, f"08-reports/{path.name}", "HTML report")
    o.table("09-audit/audit.csv", "every command that changed data: when, who, what",
            ["at", "operator", "command", "details"],
            ([e.get("at", ""), e.get("operator", ""), e.get("command", ""),
              json.dumps({k: v for k, v in e.items() if k not in ("at", "operator", "command")}, default=str)]
             for e in audit_entries(p)))
    o.copy(p.root / "runs" / "llm_calls.jsonl", "09-audit/llm_calls.jsonl", "model calls and their cost")
    _index(p, out, o, flow)
    return out


def _index(p: Project, out: Path, o: _Out, flow: list[str]) -> None:
    st = status(p)
    lines = [f"# {p.root.resolve().name}: results", "",
             "Generated by `litreview export` from data/; do not edit (it is rewritten each time).", "",
             "## PRISMA flow", "", *[f"- {x}" for x in flow], "",
             "## Stages", "", *[f"- **{name}**: {s.status}, {s.message}" for name, s in st.states], ""]
    if st.deviations:
        lines += ["## Deviations", "", *[f"- {d.requirement} {d.setting} = {d.value!r} (default {d.default!r})"
                                           + (f": {d.note}" if d.note else "") for d in st.deviations], ""]
    lines += ["## Files", ""]
    folder = None
    for rel, what in o.lines:
        top = rel.split("/")[0]
        if top != folder:
            lines += ["", f"### {top}", ""] if folder else [f"### {top}", ""]
            folder = top
        lines.append(f"- `{rel}`: {what}")
    (out / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

