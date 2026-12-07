"""The people of the test: fills every sheet in sheets/outbox that has not come back yet and puts
the filled copy in sheets/inbox, as the reviewers would.

How they answer (from the kit made by kit.py, i.e. what the 2026 review decided):
- screening (calibration, the records the policy sends to people, adjudication): the 2026 final
  decision for the paper. The second reviewer gives the other answer on a few calibration papers
  (about 1 in 15, fixed by the paper id), so the reviewers do not agree perfectly.
- an exclusion names the criterion of our protocol closest to the 2026 reason.
- charting pilot: the 2026 value of each field; checks: "correct" when the AI value matches the
  2026 value, else "wrong" with the 2026 value; adjudication: the 2026 value.

    uv run python scripts/gui_test/people.py <project> <kit>

The kit is the folder kit.py makes (papers.json and the 2026 full-text prompt); kit.py itself is
not in the repository (it reads the 2026 review folder through the local 2026 scripts).
"""
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

from lit_review.core import sheets
from lit_review.core.project import Project
from lit_review.stages import extraction


def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def criteria(text: str) -> dict[str, str]:
    """id -> the criterion's line (its name and what it says), from the lines 'I1. NAME. ...' of a
    prompt, also as list items ('- **E2. NAME.** ...')."""
    pattern = r"^\s*(?:[-*+]\s+)?\**((?:I|E|FT)\d+)\.\s*(.+)$"
    return {m.group(1): m.group(2).replace("*", "").strip().lower() for m in re.finditer(pattern, text, re.MULTILINE)}


STOP = {"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is", "it", "its", "no", "non", "not", "of",
        "on", "only", "or", "the", "this", "to", "with", "without",
        # words every criterion of a screening prompt uses
        "abstract", "article", "claim", "claimed", "criterion", "full", "methods", "must", "paper", "papers",
        "report", "reported", "reports", "shows", "study", "studies", "text", "verified", "verify"}


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text) if w not in STOP and len(w) > 2}


# what a criterion is about: how it is recognised in a criterion's text, and in our criteria's names
CONCEPTS = [("classical", ["classical", " rl "], ["classical", "rl agent"]),
            ("agentic", ["agentic", "decision-making"], ["agentic", "agent"]),
            ("healthcare", ["healthcare", "clinical", "domain"], ["healthcare", "health", "clinical", "biomedical"]),
            ("evaluation", ["evaluation", "results", "protocol"], ["evaluation"]),
            ("editorial", ["editorial", "commentary", "non-research"], ["editorial", "commentary"]),
            ("date", ["2023", "date"], ["2023", "date"]),
            ("secondary", ["secondary", "systematic review"], ["secondary", "review"])]


def closest(code_2026: str, old: dict[str, str], ours: dict[str, str]) -> str:
    """Our exclusion criterion for the reason the 2026 review gave: the first one (full-text checks
    first for an inclusion criterion or a full-text check the paper failed) whose name is about the
    same thing; when none is, the one sharing most words."""
    code = code_2026.split(";")[0].strip()
    text = f" {old.get(code, '')} "
    excl = {k: v for k, v in ours.items() if not k.startswith("I")}
    names = {k: v.split(".")[0] for k, v in excl.items()}
    ft_first = code.startswith(("I", "FT"))
    order = sorted(excl, key=lambda k: (k.startswith("FT") != ft_first, list(excl).index(k)))
    for _, found_by, named_by in CONCEPTS:
        if any(w in text for w in found_by):
            for k in order:
                if any(w in f" {names[k]} " for w in named_by):
                    return k
            break
    want = words(text)

    def score(k: str) -> float:  # shared words, relative to the criteria's lengths
        w = words(excl[k])
        return len(want & w) / ((len(want) * len(w)) ** 0.5 or 1)
    return max(order, key=lambda k: (score(k), -order.index(k)))


def flip(paper_id: str) -> bool:
    return int(hashlib.sha256(paper_id.encode()).hexdigest(), 16) % 15 == 0


def main(root: Path, kit: Path) -> str:
    """Fills the sheets; returns what it filled."""
    p = Project.open(root)
    second = p.config.review.reviewers[1]
    papers = json.loads((kit / "papers.json").read_text())
    by_doi = {v["doi"]: m for m, v in papers.items() if v["doi"]}
    by_title = {norm(v["title"]): m for m, v in papers.items()}
    old = criteria((kit / "fulltext_prompt_2026.md").read_text())
    ours = criteria((p.protocol_dir / "prompts" / "fulltext.md").read_text())
    fields = {f.name: f for f in (extraction.form(p).fields if extraction.form(p) else [])}

    def master(row: dict) -> dict:
        m = by_doi.get((row.get("doi") or "").lower()) or by_title.get(norm(row.get("title", "")))
        if m is None:
            raise SystemExit(f"no 2026 paper for {row['paper_id']} {row.get('title')}")
        return papers[m]

    done = sheets.imported(p) | {f.name for f in p.inbox.glob("*.csv")}
    known = {r.sheet: r for r in sheets.records(p)}
    filled = []
    for path in sorted(p.outbox.glob("*.csv")):
        if path.name in done or path.name not in known:
            continue
        rec = known[path.name]
        with path.open(newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
            cols = list(rows[0].keys()) if rows else sheets.columns(rec)
        for row in rows:
            x = master(row)
            if rec.stage in ("abstract", "fulltext"):
                d = x[rec.stage] or (x["abstract"] if rec.stage == "fulltext" else None)  # 2026 had no full text
                if d is None:
                    continue  # 2026 has no decision for it: left empty, as a reviewer who has not done it
                if rec.purpose == "calibration" and rec.reviewer == second and flip(row["paper_id"]):
                    d = "exclude" if d == "include" else "include"
                row["decision"], row["confidence"] = d, "high"
                if d == "exclude" and rec.stage == "fulltext":
                    row["failed_criteria"] = closest(x["fulltext_failed"] or "E1", old, ours)
                row["notes"] = "simulated reviewer (2026 decision)"
            else:  # extraction
                name = row["field"] if rec.purpose != "adjudication" else row["target_id"].rpartition(":")[2]
                name = name if name in fields else row["field"]
                truth = x["values"].get(name, "")
                truth = truth if truth.strip() else "NR"
                f = fields.get(name)
                if f is not None and f.type == "category" and truth not in f.categories and truth != "NR":
                    head = re.split(r"[;,]", truth)[0].strip()  # "yes; <url>": the choice only
                    truth = head if head in f.categories else truth
                if rec.purpose == "pilot":
                    row["value"] = truth
                elif rec.purpose == "verification":
                    ai = row["shown"]
                    try:
                        ok = extraction.same(extraction.parse_value(truth, fields[name]),
                                             extraction.parse_value(ai or "NR", fields[name]), fields[name])
                    except ValueError:
                        ok = False
                    row["check"], row["value"] = ("correct", "") if ok else ("wrong", truth)
                else:  # adjudication
                    row["check"], row["value"] = "value", truth
                row["notes"] = "simulated reviewer (2026 value)"
        dest = p.inbox / path.name
        with dest.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, cols)
            w.writeheader()
            w.writerows(rows)
        filled.append(path.name)
    return "filled: " + (", ".join(filled) if filled else "nothing to fill")


if __name__ == "__main__":
    print(main(Path(sys.argv[1]), Path(sys.argv[2])))
