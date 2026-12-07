"""The review.toml settings as a form: comments kept, checked before writing, the AI of each
screening stage on its own."""
import pytest

from lit_review.core import editing as E
from lit_review.core.project import Project, init


@pytest.fixture
def project(tmp_path):
    return init(tmp_path / "rev", "scoping")


def test_settings_are_written_with_the_comments_kept(project):
    values = E.read_settings(project)
    assert values["review.reviewers"] == [] and values["llm.strategy.abstract"] == "single"
    assert values["llm.models.fulltext.judge"] == project.config.llm.models["screening.judge"]  # shared model
    changed = E.write_settings(project, {"review.reviewers": ["Ann", " Ben ", ""], "review.adjudicator": " Cat ",
                                         "llm.strategy.fulltext": "dual", "llm.models.abstract.reviewer_a": "claude_opus_4_7",
                                         "protocol.registration": ""})
    assert set(changed) == {"review.reviewers", "review.adjudicator", "llm.strategy.fulltext",
                            "llm.models.abstract.reviewer_a"}
    p = Project.open(project.root)
    assert p.config.review.reviewers == ["Ann", "Ben"] and p.config.review.adjudicator == "Cat"
    assert p.config.llm.strategy_for("abstract") == "single" and p.config.llm.strategy_for("fulltext") == "dual"
    assert p.config.llm.model_for("abstract.reviewer_a") == "claude_opus_4_7"
    assert p.config.llm.model_for("fulltext.reviewer_a") == p.config.llm.models["screening.reviewer_a"]
    text = (project.root / "review.toml").read_text()
    assert "# third person for disagreements" in text and "round_size = 25" in text  # the rest is kept
    assert E.write_settings(p, {"review.adjudicator": "Cat"}) == []  # nothing changed


def test_an_invalid_setting_is_not_written(project):
    before = (project.root / "review.toml").read_text()
    with pytest.raises(ValueError, match="not saved"):
        E.write_settings(project, {"llm.strategy.abstract": "triple"})
    assert (project.root / "review.toml").read_text() == before


def test_a_short_review_toml_gets_the_tables_it_needs(project):
    (project.root / "review.toml").write_text('[review]\ntype = "scoping"\n')
    p = Project.open(project.root)
    E.write_settings(p, {"llm.models.fulltext.judge": "gpt4o", "llm.strategy.fulltext": "dual"})
    p = Project.open(project.root)
    assert p.config.llm.model_for("fulltext.judge") == "gpt4o" and p.config.llm.strategy_for("fulltext") == "dual"


def test_one_strategy_for_every_task_still_reads_and_is_split_when_changed(project):
    (project.root / "review.toml").write_text('[review]\ntype = "scoping"\n[llm]\nstrategy = "dual"\n')
    p = Project.open(project.root)
    assert {p.config.llm.strategy_for(t) for t in ("abstract", "fulltext", "extraction")} == {"dual"}
    assert E.read_settings(p)["llm.strategy.extraction"] == "dual"
    assert E.write_settings(p, {"llm.strategy.abstract": "single"}) == ["llm.strategy.abstract"]
    p = Project.open(project.root)
    assert [p.config.llm.strategy_for(t) for t in ("abstract", "fulltext", "extraction")] == ["single", "dual", "dual"]


def test_settings_of_each_type_of_review(project, tmp_path):
    assert "stages.appraisal.tool" not in [s.key for s in E.settings_for(project)]  # scoping: no risk of bias
    assert "stages.appraisal.tool" in [s.key for s in E.settings_for(init(tmp_path / "sys", "systematic"))]
    assert "Critical appraisal" not in (project.protocol_dir / "protocol.md").read_text()
