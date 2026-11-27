"""A review project: one folder with review.toml, the protocol, the data, reviewer sheets,
reports and the audit log."""
from __future__ import annotations

import getpass
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from lit_review.core.config import Config, default_text, load_config

CONFIG = "review.toml"
AUDIT = "audit.jsonl"
HOME_ENV = "LITREVIEW_HOME"


def reviews_home() -> Path:
    """Where projects named without a path go: $LITREVIEW_HOME, else reviews/ in the LitReview
    folder (a source checkout), else reviews/ in the current folder."""
    if os.environ.get(HOME_ENV):
        return Path(os.environ[HOME_ENV]).expanduser()
    repo = Path(__file__).resolve().parents[3]
    return (repo if (repo / "pyproject.toml").exists() else Path.cwd()) / "reviews"


def locate(name: str) -> Path:
    """A project folder as given: a bare name (no "/", "~" or ".") is a project under
    reviews_home(), unless a project of that name is in the current folder; anything else is
    a path."""
    path = Path(name).expanduser()
    if name in (".", "..") or path.is_absolute() or len(path.parts) > 1 or name.startswith((".", "~")):
        return path
    return path if (path / CONFIG).exists() else reviews_home() / name

REVIEW_TYPES = {  # the choice at `init`: what each type of review is for
    "scoping": "scoping review: maps the evidence on a broad question (JBI; PRISMA-ScR); data charting "
               "and a descriptive synthesis; no risk of bias, meta-analysis or GRADE",
    "systematic": "systematic review: answers a focused question (PRISMA 2020); data extraction, risk of "
                  "bias, meta-analysis and GRADE",
}

PROTOCOL_TEMPLATES = {
    "scoping": """# Protocol: scoping review

Follows the JBI Manual for Evidence Synthesis (scoping reviews); reported with PRISMA-ScR. Lock it
before screening with `litreview protocol lock`.

## Title

## Review question

## Objectives

## Eligibility criteria (PCC)
- Population:
- Concept:
- Context:
- Types of sources of evidence:

## Information sources and search strategy

## Selection of sources of evidence

## Data charting
The charting form is protocol/extraction_form.md.

## Synthesis of results
Descriptive: tables of characteristics, counts by field, figures.

## Registration
""",
    "systematic": """# Protocol: systematic review

Reported with PRISMA 2020 (the protocol with PRISMA-P). Lock it before screening with
`litreview protocol lock`.

## Title

## Review question

## Objectives

## Eligibility criteria (PICO)
- Population:
- Intervention or exposure:
- Comparator:
- Outcomes (primary, secondary):
- Study designs:

## Information sources and search strategy

## Study selection

## Data extraction
The extraction form is protocol/extraction_form.md.

## Risk of bias
The tool (RoB 2, ROBINS-I, ...), in protocol/appraisal_tool.md.

## Effect measures and synthesis
The outcomes and effect measures (protocol/outcomes.md), the meta-analysis model, heterogeneity,
small-study effects.

## Certainty of evidence
GRADE, per outcome.

## Registration
PROSPERO or OSF.
""",
}

_QUESTION = {"scoping": "PCC: population, concept, context",
             "systematic": "PICO: population, intervention, comparator, outcomes; the study designs"}
_ABSTRACT = """# Title and abstract screening

You screen the title and abstract of one paper for a {kind} review and decide whether it goes
on to full-text screening. Base the decision only on the text given.

## Review question

The question and its background ({question}).

## Inclusion criteria (all must be plausibly met)

I1. FIRST INCLUSION CRITERION. What it requires.

## Exclusion criteria (any one excludes)

E1. FIRST EXCLUSION CRITERION. What it covers.

## Decision rules

- Include when every inclusion criterion is plausibly met and no exclusion criterion clearly
  applies. Missing information is not evidence against the paper.
- Exclude only on a clear disqualifying signal, and name the criterion.
- When the abstract is genuinely ambiguous on a criterion, prefer include and mark the paper
  unsure: recall matters more than precision at this stage, and full-text screening follows.

## Examples

Add worked examples from this review: a title and abstract, the decision and why.
"""
_FULLTEXT = """# Full-text screening

You screen the full text of one paper for a {kind} review. It passed title and abstract
screening; verify every criterion in the methods and results, not only the abstract.

## Review question

The question and its background ({question}).

## Inclusion criteria (all must be verified in the full text)

I1. FIRST INCLUSION CRITERION. What it requires, and where in the paper to verify it.

## Exclusion criteria (any one excludes)

E1. FIRST EXCLUSION CRITERION. What it covers.

## Full-text exclusions (checks only the full text allows)

FT1. FIRST FULL-TEXT CHECK. E.g. the methods contradict a claim of the abstract.

## Decision rules

- Include only when every inclusion criterion is verified and no exclusion applies.
- Exclude only when a criterion is verifiably failed; cite the section that shows it.
- When a section needed to verify a criterion is missing or unreadable, or a criterion is a
  genuine close call, mark the paper unsure: a person decides.

## Examples

Add worked examples from this review: what the methods show, the decision and why.
"""
PROMPT_TEMPLATES = {  # protocol/prompts/<stage>.md of a new project, by type of review
    kind: {"abstract": _ABSTRACT.format(kind=kind, question=_QUESTION[kind]),
           "fulltext": _FULLTEXT.format(kind=kind, question=_QUESTION[kind])}
    for kind in ("scoping", "systematic")
}

CRITERIA_TEMPLATES = {  # criteria.md of a project made before the prompts
    "scoping": """## Question
The research question and background, as given to the models and the reviewers (PCC: population,
concept, context).
## Inclusion
1. First inclusion criterion
## Exclusion
1. First exclusion criterion
""",
    "systematic": """## Question
The research question and background, as given to the models and the reviewers (PICO: population,
intervention, comparator, outcomes; the study designs).
## Inclusion
1. First inclusion criterion
## Exclusion
1. First exclusion criterion
""",
}


@dataclass(frozen=True)
class Project:
    root: Path
    config: Config

    @classmethod
    def open(cls, root: Path) -> Project:
        path = root / CONFIG
        if not path.exists():
            raise FileNotFoundError(f"{path} not found; create a project with `litreview init {root}`")
        return cls(root, load_config(path))

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def protocol_dir(self) -> Path:
        return self.root / "protocol"

    @property
    def outbox(self) -> Path:
        return self.root / "sheets" / "outbox"

    @property
    def inbox(self) -> Path:
        return self.root / "sheets" / "inbox"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def searches(self) -> Path:
        """Database exports to import: put them here; imported ones move to searches/imported/."""
        return self.root / "searches"

    @property
    def fulltexts(self) -> Path:
        """Full texts found by hand, named <paper number>.pdf, and the list of the ones to find."""
        return self.root / "fulltexts"

    def folders(self) -> None:
        """The folders people put files in (made for a project older than them too)."""
        for d in (self.outbox, self.inbox, self.searches, self.fulltexts):
            d.mkdir(parents=True, exist_ok=True)

    def rel(self, path: Path) -> str:
        """A path as shown to the user: relative to the project folder when inside it."""
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)


def init(root: Path, review_type: str) -> Project:
    """A new project folder: review.toml (the defaults, with the review type), the templates of
    that type of review (protocol.md, the two screening prompts) and the empty sheet folders. Never overwrites an existing
    review.toml."""
    if review_type not in REVIEW_TYPES:
        raise ValueError(f"the type of review is scoping or systematic, not {review_type!r}")
    if (root / CONFIG).exists():
        raise FileExistsError(f"{root / CONFIG} exists")
    root.mkdir(parents=True, exist_ok=True)
    text = default_text().replace('type = "scoping"', f'type = "{review_type}"', 1)
    (root / CONFIG).write_text(text)
    project = Project.open(root)
    project.protocol_dir.mkdir(exist_ok=True)
    files = {"protocol.md": PROTOCOL_TEMPLATES[review_type],
             **{f"prompts/{stage}.md": text for stage, text in PROMPT_TEMPLATES[review_type].items()}}
    for name, template in files.items():
        path = project.protocol_dir / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(template)
    for d in (project.reports, project.data):
        d.mkdir(parents=True, exist_ok=True)
    project.folders()
    return project


def audit(project: Project, command: str, **details) -> None:
    """One line per command that changes data: when, what, who, and the details given."""
    entry = {"at": datetime.now(UTC).isoformat(), "command": command, "operator": getpass.getuser(), **details}
    with (project.root / AUDIT).open("a") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def audit_entries(project: Project) -> list[dict]:
    path = project.root / AUDIT
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
