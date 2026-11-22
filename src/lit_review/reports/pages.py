"""One function per report page. Each returns (file name, title, body HTML) built from the
project data; `write` puts them in reports/."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from lit_review import preparation as prep
from lit_review.core import gates
from lit_review.core.agreement import Agreement
from lit_review.core.project import Project
from lit_review.reports import prisma
from lit_review.reports.html import PAGES, Raw, esc, kappa, kpis, methods, n, num, page, pct, table, verdict
from lit_review.stages import identification, protocol, retrieval
from lit_review.stages.screening import ScreeningStage
from lit_review.workflow import MARK, status

STAGE_NAMES = {"abstract": "title and abstract", "fulltext": "full text"}
POLICY = {
    "ai_as_second_reviewer": "one reviewer screened every record independently and blind to the AI; the AI was the "
                             "second assessor; disagreements went to the adjudicator",
    "dual_human": "two reviewers screened every record independently; disagreements went to the adjudicator",
    "ai_plus_uncertain": "the AI decided alone except records it marked unsure, which one reviewer decided "
                         "after seeing the AI output",
}


def _titles(project: Project) -> dict[str, str]:
    return {p.paper_id: p.title for p in prep.papers(project.data)}


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


# --- status, PRISMA, protocol, identification, retrieval ---------------------------


def status_page(project: Project):
    st = status(project)
    rows = []
    for name, s in st.states:
        lines = "<br>".join(esc(d) for d in s.details)
        nxt = "" if s.status == "done" or not s.actions else esc(s.actions[0].command)
        rows.append([Raw(f'<span style="white-space:nowrap">{MARK[s.status]} {esc(name)}</span>'),
                     Raw(f"{esc(s.message)}<br><span class=muted>{lines}</span>"), Raw(f"<code>{nxt}</code>")])
    devs = [[d.requirement, d.setting, repr(d.value), repr(d.default), d.note] for d in st.deviations]
    nxt = st.next.command if st.next else "nothing to do"
    body = (f"<p>Next step: <code>{esc(nxt)}</code></p>"
            + table(["Stage", "Where it stands", "Next command"], rows)
            + "<p class=note>✔ done · ▶ in progress · … waiting for people · ✘ failed · · blocked</p>"
            + "<h2>Deviations from the defaults</h2><p class=note>Each needs fixing or a justification in the "
              "Methods. Requirements R1–R15 are listed in docs/WORKFLOW.md §2.</p>"
            + table(["Req.", "Setting", "Value", "Default", "Note"], devs))
    return "status.html", "Review status", body


def prisma_page(project: Project):
    f = prisma.flow(project)
    scoping = project.config.review.type == "scoping"
    body = ""
    if not f.final:
        body += ('<p class="warn">Not final: some records still wait for a decision, a retrieval or a parse '
                 '(shown in grey). Regenerate when `litreview status` shows every stage done.</p>')
    body += prisma.svg(f, scoping)
    if f.outside:
        body += (f'<p class="note">{n(f.outside)} full-text decisions on papers the abstract stage excluded are not '
                 "counted (deviation R14).</p>")
    tot = lambda c: sum(c.values())
    rs = f.rounds
    rows = [["Records identified", tot(Counter({r: sum(c.get(r, 0) for c in f.identified.values()) for r in rs}))],
            ["Duplicates removed", tot(f.duplicates)], ["Records screened", tot(f.screened)],
            ["Records excluded", tot(f.screen_excluded)], ["Records awaiting a decision", tot(f.screen_pending)],
            ["Reports sought", tot(f.sought)], ["Reports not retrieved", tot(f.not_retrieved)],
            ["Reports awaiting retrieval", tot(f.retrieval_pending)], ["Reports assessed", tot(f.assessed)],
            ["Reports excluded", tot(f.excluded)], ["Reports awaiting a decision", tot(f.assessed_pending)],
            ["Included", tot(f.included)]]
    body += "<h2>The numbers</h2>" + table(["Box", "n"], [[a, n(b)] for a, b in rows], {1})
    dbs = sorted(f.identified)
    text = (f"The searches of {_and(dbs)} identified {n(rows[0][1])} records; after {n(rows[1][1])} duplicates were "
            f"removed, {n(rows[2][1])} records were screened on title and abstract and {n(rows[3][1])} were excluded. "
            f"Of {n(rows[5][1])} reports sought, {n(rows[6][1])} could not be retrieved; {n(rows[8][1])} were assessed "
            f"in full text and {n(rows[9][1])} excluded, leaving {n(rows[11][1])} "
            f"{'sources of evidence' if scoping else 'studies'} included.")
    if len(rs) > 1:
        text += f" The search was run in {len(rs)} rounds; the diagram gives each count by round."
    return "prisma.html", "PRISMA flow diagram", body + methods(text)


def protocol_page(project: Project):
    vs = protocol.versions(project)
    if not vs:
        return "protocol.html", "Protocol", "<p>The protocol is not locked yet.</p>"
    cur = vs[-1]
    reg = cur.registration or "not registered"
    body = kpis([("current version", f"v{cur.version}"), ("locked", cur.locked_at[:10]), ("registration", reg)])
    body += "<h2>Versions</h2>" + table(["Version", "Locked", "Reason", "Criteria (sha256)", "Task versions"],
                                        [[f"v{v.version}", v.locked_at[:10], v.reason, v.criteria_sha256[:10],
                                          ", ".join(f"{k} {h}" for k, h in v.task_hashes.items())] for v in vs])
    body += f"<h2>Eligibility criteria (v{cur.version})</h2><pre>{esc(cur.criteria_text)}</pre>"
    text = (f"The protocol and eligibility criteria were fixed before screening (version {cur.version}, "
            f"{cur.locked_at[:10]}); {'it was registered as ' + reg if cur.registration else 'it was not registered'}.")
    if len(vs) > 1:
        text += " Amendments: " + "; ".join(f"v{v.version} ({v.locked_at[:10]}): {v.reason}" for v in vs[1:]) + "."
    return "protocol.html", "Protocol", body + methods(text)


def identification_page(project: Project):
    ss = prep.searches(project.data)
    rows = [[prep.search_round(r), r.run.source, str(r.run.run_at)[:10], r.run.query, n(len(r.papers))]
            for r in sorted(ss, key=lambda r: (prep.search_round(r), r.run.source))]
    c = identification.counts(project)
    totals = [[r, n(x["identified"]), n(x["identified"] - x["unique"]), n(x["unique"])] for r, x in c.items()]
    body = "<h2>Searches</h2>" + table(["Round", "Database", "Run", "Search strategy", "Records"], rows, {4})
    body += "<h2>Deduplication</h2>" + table(["Round", "Records", "Duplicates", "New unique records"], totals, {1, 2, 3})
    dates = {}
    for r in ss:
        dates.setdefault(prep.search_round(r), set()).add(str(r.run.run_at)[:10])
    text = "; ".join(f"round {r}: {_and(sorted({x.run.source for x in ss if prep.search_round(x) == r}))}, "
                     f"run {_and(sorted(d))}, {n(c[r]['identified'])} records, {n(c[r]['unique'])} new after deduplication"
                     for r, d in sorted(dates.items()))
    return "identification.html", "Identification", body + methods(f"Searches by round — {text}." if text else "No searches.")


def retrieval_page(project: Project):
    want = retrieval.sought(project)
    rs, docs, titles = prep.retrievals(project.data), prep.fulltext_documents(project.data), _titles(project)
    reasons = Counter(prep.not_retrieved_reason(rs[p]) or "reason not recorded" for p in want
                      if p in rs and rs[p].status == "not_retrieved")
    waiting = sorted(p for p in want if p not in docs and not (p in rs and rs[p].status == "not_retrieved"))
    body = kpis([("sought", n(len(want))), ("ready (parsed)", n(len(want & set(docs)))),
                 ("not retrieved", n(sum(reasons.values()))), ("waiting", n(len(waiting)))])
    body += "<h2>Not retrieved, by reason</h2>" + table(["Reason", "Reports"], [[k, n(v)] for k, v in reasons.most_common()], {1})
    body += "<h2>Waiting for an upload or a parse</h2>" + table(
        ["Paper", "Title", "State"], [[p, titles.get(p, ""), rs[p].status if p in rs else "not sought"] for p in waiting])
    text = (f"Full texts were sought for {n(len(want))} records; {n(sum(reasons.values()))} could not be obtained "
            f"({'; '.join(f'{k}: {v}' for k, v in reasons.most_common())}).")
    return "retrieval.html", "Full-text retrieval", body + methods(text)


# --- screening stages ------------------------------------------------------------


def _pair_rows(pairs: dict[str, Agreement]) -> list[list]:
    return [[pair.replace("|", " vs "), n(a.n), pct(a.agreement), kappa(a), num(a.pabak)] for pair, a in pairs.items()]


def calibration_page(project: Project, stage: str):
    s = ScreeningStage(stage)
    cfg = s.settings(project).calibration
    file, title = f"{stage}-calibration.html", f"{STAGE_NAMES[stage].capitalize()} calibration"
    if protocol.current(project) is None:
        return file, title, "<p>The protocol is not locked yet.</p>"
    cal, samples, titles = s.calibration(project), {x.sample_id: x for x in s.samples(project, "calibration")}, _titles(project)
    body = (f"<p>Rounds of {cfg.round_size} papers, screened by every reviewer independently"
            f"{', blind to the AI' if cfg.blind else ', <b>with the AI output shown</b>'}. A round passes at "
            f"κ ≥ {cfg.kappa_threshold:.2f} and agreement ≥ {cfg.agreement_threshold:.0%}; the gate opens when "
            f"{'the latest round passes' if cfg.gate_on == 'latest' else 'all rounds pooled pass'} after at least "
            f"{cfg.min_rounds} rounds.</p>")
    body += "<p>Gate: " + verdict(cal.passed).html + "".join(f"<br><span class=muted>{esc(r)}</span>" for r in cal.reasons) + "</p>"
    rows = []
    for r in cal.rounds:
        state = None if not r.complete else not r.failed
        for pair, a in r.pairs.items() or [("—", None)]:
            rows.append([r.round, n(r.n), pair.replace("|", " vs "), "yes" if samples[r.sample_id].blind else "no",
                         pct(a.agreement) if a else "—", kappa(a) if a else "—", num(a.pabak) if a else "—",
                         verdict(state, "unresolved disagreements" if r.unresolved else
                                 ("waiting" if not r.complete else "; ".join(r.failed) or "passed"))])
    for pair, a in cal.pooled.items():
        rows.append(["pooled", n(a.n), pair.replace("|", " vs "), "", pct(a.agreement), kappa(a), num(a.pabak), ""])
    body += "<h2>Rounds</h2>" + table(["Round", "Papers", "Reviewers", "Blind", "Agreement", "κ (95% CI)", "PABAK",
                                       "Verdict"], rows, {1})
    dis = []
    for r in cal.rounds:
        by = gates.sample_judgments(samples[r.sample_id], s.judgments(project))
        for p in sorted({p for a in r.pairs.values() for p in a.disagreements}):
            labels = "; ".join(f"{rv}: {lab[p]}" for rv, lab in r.reviewer_labels.items() if p in lab)
            adj = by[p][1]
            res = f"{gates.label(adj)} ({adj.reviewer})" if adj else "unresolved"
            dis.append([r.round, p, titles.get(p, ""), labels, verdict(adj is not None, res)])
    body += "<h2>Disagreements and their resolution</h2>" + table(["Round", "Paper", "Title", "Labels", "Resolution"], dis)
    if cal.rounds:
        reviewers = sorted({rv for x in samples.values() for rv in x.assignments})
        per = "; ".join(f"round {r.round}: " + ", ".join(f"κ {kappa(a)}, agreement {pct(a.agreement)}"
                                                        for a in r.pairs.values()) for r in cal.rounds)
        pooled = ", ".join(f"κ {kappa(a)}" for a in cal.pooled.values())
        text = (f"Before {STAGE_NAMES[stage]} screening, {_and(reviewers)} independently screened {len(cal.rounds)} "
                f"calibration round(s) of {cfg.round_size} randomly drawn records"
                f"{' without seeing the AI decisions' if cfg.blind else ' with the AI decisions shown'}; agreement was "
                f"measured with Cohen's κ (95% CI) after each round ({per}; pooled {pooled}). "
                f"{'Disagreements were resolved by discussion or by a third reviewer. ' if not any(r.unresolved for r in cal.rounds) else ''}"
                f"Screening was to start once a round reached κ ≥ {cfg.kappa_threshold:.2f} and ≥ "
                f"{cfg.agreement_threshold:.0%} agreement.")
        body += methods(text)
    return file, title, body


def _two_by_two(a: Agreement) -> str:
    labels = sorted({x for k in a.table for x in k.split("|")})
    rows = [[f"AI: {x}", *(n(a.table.get(f"{x}|{y}", 0)) for y in labels)] for x in labels]
    return table(["", *(f"consensus: {y}" for y in labels)], rows, set(range(1, len(labels) + 1)))


def validation_page(project: Project, stage: str):
    s = ScreeningStage(stage)
    cfg = s.settings(project).validation
    file, title = f"{stage}-validation.html", f"{STAGE_NAMES[stage].capitalize()} validation of the AI"
    if protocol.current(project) is None:
        return file, title, "<p>The protocol is not locked yet.</p>"
    val, titles = s.validation(project), _titles(project)
    vs = s.samples(project, "validation")
    body = (f"<p>A validation set of {cfg.size} records, each labelled by {cfg.reviewers_per_paper} reviewer(s)"
            f"{', blind to the AI' if cfg.blind else ', <b>with the AI output shown</b>'}; the calibration papers' "
            f"consensus labels are scored too. The AI passes at κ ≥ {cfg.kappa_threshold:.2f}"
            f"{f' and sensitivity ≥ {cfg.min_sensitivity:.2f}' if cfg.min_sensitivity else ''}, counting its "
            f"'unsure' as <b>{esc(cfg.unsure)}</b>.</p>")
    body += "<p>Gate: " + verdict(val.passed).html + "".join(f"<br><span class=muted>{esc(r)}</span>" for r in val.reasons) + "</p>"
    n_val = sum(len(x.paper_ids) for x in vs)
    body += kpis([("reference papers", n(len(val.gold))), ("calibration papers", n(len(val.gold) - n_val)),
                  ("validation papers", n(n_val))])
    body += f"<p>Classifier: <code>{esc(val.signature or 'not run yet')}</code></p>"
    if val.ai_views:
        rows = [[("▶ " if m == cfg.unsure else "") + m, n(a.n), kappa(a), num(a.sensitivity), num(a.specificity),
                 pct(a.agreement)] for m, a in val.ai_views.items()]
        body += "<h2>AI vs human consensus</h2><p class=note>▶ the view the gate uses. as_include: an unsure paper " \
                "counts as include (it goes on to a person); as_labelled: unsure is its own label; drop: unsure papers " \
                "left out.</p>" + table(["Unsure counted", "n", "κ (95% CI)", "Sensitivity", "Specificity", "Agreement"],
                                        rows, {1})
        body += "<h3>Confusion table (gate view)</h3>" + _two_by_two(val.ai)
        ds = s.decisions(project)
        errs = [[p, titles.get(p, ""), ", ".join(ds[p].labels), val.gold[p]]
                for p in sorted(val.gold) if p in ds and ds[p].labels != [val.gold[p]]]
        body += ("<h2>Papers where the AI label differs from the consensus</h2><p class=note>The AI's own label, "
                 "unsure included.</p>" + table(["Paper", "Title", "AI", "Consensus"], errs))
    for r in val.rounds:
        if r.pairs:
            body += "<h2>Reviewer vs reviewer on the validation set</h2>" + table(
                ["Reviewers", "n", "Agreement", "κ (95% CI)", "PABAK"], _pair_rows(r.pairs), {1})
    if val.ai:
        a = val.ai
        unsure = sum(ds[p].labels == ["unsure"] for p in val.gold if p in ds)
        how = {"as_include": f"the {n(unsure)} records the AI marked unsure counted as includes",
               "as_labelled": f"the {n(unsure)} records the AI marked unsure counted as a third label",
               "drop": f"the {n(unsure)} records the AI marked unsure left out (n = {n(a.n)})"}[cfg.unsure]
        text = (f"Before the full {STAGE_NAMES[stage]} screen, the AI ({val.signature}) was compared with the human "
                f"consensus on {n(len(val.gold))} records ({n(len(val.gold) - n_val)} calibration and {n(n_val)} "
                f"validation records, labelled by {cfg.reviewers_per_paper} reviewer(s) each"
                f"{', blind to the AI' if cfg.blind else ', who saw the AI output'}). With {how}: κ {kappa(a)}, "
                f"sensitivity {num(a.sensitivity)}, specificity {num(a.specificity)}.")
        body += methods(text)
    return file, title, body


def screening_page(project: Project, stage: str):
    s = ScreeningStage(stage)
    cfg = s.settings(project).screening
    file, title = f"{stage}-screening.html", f"{STAGE_NAMES[stage].capitalize()} screening"
    if protocol.current(project) is None:
        return file, title, "<p>The protocol is not locked yet.</p>"
    pop, ds, fs = s.population(project), s.decisions(project), s.finals(project)
    criteria = {c.id: c.text for c in protocol.task(project, stage).criteria}
    body = f"<p>Human policy: <b>{esc(cfg.human_policy)}</b> — {esc(POLICY[cfg.human_policy])}.</p>"
    body += kpis([("records in the stage", n(len(pop))), ("AI decisions", n(sum(p in ds for p in pop))),
                  ("final", n(len(fs))), ("waiting", n(len(pop) - len(fs)))])
    grid = Counter((f.labels[0], f.basis) for f in fs)
    bases = ["model-auto", "human", "adjudicated"]
    labels = sorted({f.labels[0] for f in fs})
    body += "<h2>Final decisions, by who decided</h2>" + table(
        ["Label", "AI alone", "People", "Adjudicated", "Total"],
        [[lab, *(n(grid.get((lab, b), 0)) for b in bases), n(sum(grid.get((lab, b), 0) for b in bases))] for lab in labels],
        {1, 2, 3, 4})
    ai = Counter(d.labels[0] for p, d in ds.items() if p in set(pop))
    body += "<h2>AI decisions</h2>" + table(["AI label", "Records"], [[k, n(v)] for k, v in ai.most_common()], {1})
    js = [h for h in s.judgments(project) if h.target_id and gates.ext(h).get("role") != "adjudicator"]
    labels_of = {d.decision_id: d.labels for d in ds.values()}
    on_unsure = [h for h in js if labels_of.get(h.target_id) == ["unsure"]]
    on_firm = [h for h in js if h.target_id in labels_of and labels_of[h.target_id] != ["unsure"]]
    corrected, reviewed = sum(h.action == "correct" for h in on_firm), len(on_firm)
    decided = Counter(gates.label(h) for h in on_unsure)
    audits = [a for a in s.assignments(project) if a.reason == "audit"]
    by_target = {h.target_id: h for h in js}
    missed = sum(1 for a in audits if a.decision_id in by_target and gates.label(by_target[a.decision_id]) == "include")
    body += "<h2>People and the AI</h2>" + table(["Measure", "Value"], [
        ["Records the AI marked unsure, decided by a person",
         f"{n(len(on_unsure))} (include {n(decided.get('include', 0))}, exclude {n(decided.get('exclude', 0))})"],
        ["Human judgments on a firm AI include / exclude", n(reviewed)],
        ["… where the person disagreed with the AI", f"{n(corrected)} ({pct(corrected / reviewed) if reviewed else '—'})"],
        ["Audited AI-only excludes", n(len(audits))],
        ["… that a person included (missed by the AI)", n(missed)],
        ["Final decisions resting on a low-confidence human judgment", n(len(s.low_confidence(project)))]], {1})
    reasons = Counter(c for f in fs if f.labels == ["exclude"] for c in (f.failed_criteria or ["reason not recorded"]))
    body += "<h2>Exclusion reasons</h2><p class=note>A record excluded on several criteria counts under each.</p>" + table(
        ["Criterion", "Heading", "Records"], [[c, prisma.short(criteria[c], 90) if c in criteria else "", n(v)]
                                              for c, v in reasons.most_common()], {2})
    devs = [[d.requirement, d.setting, repr(d.value), d.note] for d in s.deviations(project)]
    if devs:
        body += "<h2>Deviations recorded in the data</h2>" + table(["Req.", "What", "Value", "Note"], devs)
    final_labels = Counter(f.labels[0] for f in fs)
    text = (f"In the full {STAGE_NAMES[stage]} screen, {POLICY[cfg.human_policy]}. Of {n(len(pop))} records, "
            f"{n(final_labels.get('include', 0))} were included and {n(final_labels.get('exclude', 0))} excluded"
            f"{f'; {n(len(pop) - len(fs))} await a decision' if len(pop) > len(fs) else ''}. "
            f"People decided the {n(len(on_unsure))} records the AI marked unsure"
            + (f", and disagreed with {n(corrected)} of the {n(reviewed)} firm AI decisions they judged." if reviewed else "."))
    if audits:
        text += f" A random audit of {n(len(audits))} AI-only exclusions found {n(missed)} that a person included."
    return file, title, body + methods(text)


# --- writing ---------------------------------------------------------------------


# --- extraction ------------------------------------------------------------------


def extraction_page(project: Project):
    from lit_review.stages import extraction as ex
    f, pop, cfg = ex.form(project), ex.population(project), project.config.stages.extraction
    if f is None:
        body = "<p class=note>No confirmed extraction form yet (protocol/extraction_form.md, then "
        body += "<code>litreview form confirm</code>).</p>"
        return "extraction.html", "Data extraction", body
    ai, finals = ex.ai_records(project), ex.finals(project)
    pop_set = set(pop)
    recs = [r for (p, _), r in ai.items() if p in pop_set]
    corr = ex.corrections(project)
    by_field: dict[str, Counter] = {x.name: Counter() for x in f.fields}
    for r in recs:
        h, a = corr.get(r.record_id, (None, None))
        c = by_field[r.field]
        c["records"] += 1
        c["not reported"] += r.value is None
        if h is not None:
            c["checked"] += 1
            c["corrected by reviewer"] += h.action == "correct"
        if a is not None:
            c["adjudicated"] += 1
            c["final corrected"] += a.action == "correct"
        elif h is not None and h.action == "correct" and not cfg.run.adjudicate_corrections:
            c["final corrected"] += 1
    rounds = [ex.evaluate_pilot(project, s) for s in ex.pilots(project)]
    n_checked = sum(c["checked"] for c in by_field.values())
    n_corr = sum(c["final corrected"] for c in by_field.values())
    body = kpis([("form version", f"v{f.version}"), ("fields", n(len(f.fields))), ("included studies", n(len(pop))),
                 ("AI records", n(len(recs))), ("checked by a person", n(n_checked)),
                 ("corrected", n(n_corr)), ("final", n(len(finals)))])
    body += "<h2>Pilot of the form (R11)</h2>" + table(
        ["Round", "Papers", "Reviewers agree", "AI agrees with consensus", "Result"],
        [[r.round, n(len(r.papers)), pct(r.human), pct(r.ai),
          verdict(ex.pilot_passed(project, r) if r.complete else None, "" if r.complete else "incomplete")]
         for r in rounds], {1, 2, 3})
    if rounds:
        thr = cfg.pilot.field_agreement_threshold
        low = [x for x in rounds[-1].fields if (x.human is not None and x.human < thr) or (x.ai is not None and x.ai < thr)]
        body += f"<h3>Fields below {pct(thr)} in round {rounds[-1].round}</h3>" + table(
            ["Field", "Papers", "Reviewers agree", "AI agrees"], [[x.field, n(x.n), pct(x.human), pct(x.ai)] for x in low],
            {1, 2, 3})
    for d in ex.ExtractionStage().deviations(project):
        body += f"<p class=bad>Deviation: {esc(d.note)}</p>"
    body += "<h2>Checking of the AI records (R12), by field</h2>" + table(
        ["Field", "Records", "Not reported", "Checked", "Corrected by reviewer", "Adjudicated", "Final corrected",
         "Error rate"],
        [[k, n(c["records"]), n(c["not reported"]), n(c["checked"]), n(c["corrected by reviewer"]),
          n(c["adjudicated"]), n(c["final corrected"]), pct(c["final corrected"] / c["checked"] if c["checked"] else None)]
         for k, c in by_field.items()], {1, 2, 3, 4, 5, 6, 7})
    piloted = [f"{n(len(r.papers))} studies (round {r.round}; reviewers agreed on {pct(r.human)} of items, "
               f"the AI agreed with their consensus on {pct(r.ai)})" for r in rounds]
    pilot = f"The form was piloted on {_and(piloted)}. " if rounds else "The form was not piloted. "
    verify = ("A reviewer checked every AI record against the full text" if cfg.run.verification == "every_record"
              else f"A reviewer checked a random {pct(cfg.run.sample_fraction)} of the AI records")
    text = (f"Data were charted with a form of {len(f.fields)} fields (version {f.version}). {pilot}"
            f"The AI extracted every included study ({n(len(pop))}). {verify}"
            f"{'; corrections were confirmed by a third reviewer' if cfg.run.adjudicate_corrections else ''}. "
            f"{n(n_checked)} of {n(len(recs))} records were checked and {n(n_corr)} "
            f"({pct(n_corr / n_checked if n_checked else None)}) were corrected.")
    return "extraction.html", "Data extraction", body + methods(text)


def builders(project: Project) -> dict:
    out = {"status": status_page, "prisma": prisma_page, "protocol": protocol_page,
           "identification": identification_page, "retrieval": retrieval_page}
    for st in ("abstract", "fulltext"):
        out[f"{st}-calibration"] = lambda p, st=st: calibration_page(p, st)
        out[f"{st}-validation"] = lambda p, st=st: validation_page(p, st)
        out[f"{st}-screening"] = lambda p, st=st: screening_page(p, st)
    out["extraction"] = extraction_page
    return out


def write(project: Project, which: list[str] | None = None) -> list[Path]:
    """Writes the named reports (default: all) to reports/; returns their paths."""
    bs = builders(project)
    names = which or list(bs)
    unknown = [x for x in names if x not in bs]
    if unknown:
        raise ValueError(f"unknown report(s) {unknown}; choose from {list(bs)}")
    present = {f for f, _ in PAGES}
    project.reports.mkdir(parents=True, exist_ok=True)
    name = project.root.resolve().name
    paths = []
    for x in names:
        file, title, body = bs[x](project)
        path = project.reports / file
        path.write_text(page(name, file, title, body, present), encoding="utf-8")
        paths.append(path)
    return paths

