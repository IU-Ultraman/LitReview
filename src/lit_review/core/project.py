"""A review project: one folder with review.toml, the protocol, the data, reviewer sheets,
reports and the audit log."""
from __future__ import annotations

import getpass
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from lit_review.core.config import Config, default_text, load_config

CONFIG = "review.toml"
AUDIT = "audit.jsonl"

PROTOCOL_TEMPLATE = """# Protocol

Title, review question, objectives, the PCC (scoping) or PICO (systematic) framework, sources to
search, and the planned methods for screening, charting and synthesis. Lock it before screening
with `litreview protocol lock`.
"""

CRITERIA_TEMPLATE = """## Question
The research question and background, as given to the models and the reviewers.
## Inclusion
1. First inclusion criterion
## Exclusion
1. First exclusion criterion
"""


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

    def rel(self, path: Path) -> str:
        """A path as shown to the user: relative to the project folder when inside it."""
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)


def init(root: Path, review_type: str = "scoping") -> Project:
    """A new project folder: review.toml (the defaults, with the review type), protocol templates
    and the empty sheet folders. Never overwrites an existing review.toml."""
    if (root / CONFIG).exists():
        raise FileExistsError(f"{root / CONFIG} exists")
    root.mkdir(parents=True, exist_ok=True)
    text = default_text().replace('type = "scoping"', f'type = "{review_type}"', 1)
    (root / CONFIG).write_text(text)
    project = Project.open(root)
    project.protocol_dir.mkdir(exist_ok=True)
    for name, template in (("protocol.md", PROTOCOL_TEMPLATE), ("criteria.md", CRITERIA_TEMPLATE)):
        if not (project.protocol_dir / name).exists():
            (project.protocol_dir / name).write_text(template)
    for d in (project.outbox, project.inbox, project.reports, project.data):
        d.mkdir(parents=True, exist_ok=True)
    return project


def audit(project: Project, command: str, **details) -> None:
    """One line per command that changes data: when, what, who, and the details given."""
    entry = {"at": datetime.now(UTC).isoformat(), "command": command, "operator": getpass.getuser(), **details}
    with (project.root / AUDIT).open("a") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def audit_entries(project: Project) -> list[dict]:
    path = project.root / AUDIT
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
