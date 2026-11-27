"""The GUI: its action catalogue (no display needed) and the window itself, offscreen (skipped
where PySide6 cannot load, e.g. NixOS outside `nix-shell`)."""
import time

import pytest

from lit_review.gui import actions as A

STATUS_STEPS = {  # every next step `litreview status` names (stages/*.py), by stage
    "protocol": ["edit protocol/protocol.md, protocol/prompts/abstract.md and protocol/prompts/fulltext.md",
                 "litreview protocol lock"],
    "identification": ['litreview search add --round N --source <db> --query "<strategy>" <export>',
                       "litreview dedup"],
    "abstract": ["litreview calibrate new abstract", "litreview validate new abstract",
                 "litreview validate run-ai abstract", "litreview screen run abstract",
                 "litreview screen export abstract", "litreview adjudicate abstract", "litreview import <filled sheet>"],
    "retrieval": ["litreview fulltext retrieve", "litreview fulltext list", "litreview fulltext upload-folder <folder>",
                  "litreview fulltext unavailable <paper> --reason <reason>", "litreview fulltext parse"],
    "fulltext": ["litreview calibrate new fulltext", "litreview screen run fulltext"],
    "extraction": ["edit protocol/extraction_form.md", "revise protocol/extraction_form.md", "litreview form confirm",
                   "litreview extract pilot new", "litreview extract pilot run-ai", "litreview extract run",
                   "litreview extract export", "litreview extract adjudicate"],
    "appraisal": ["litreview appraise export", "litreview appraise adjudicate"],
    "effects": ["litreview effects export", "litreview effects adjudicate"],
    "certainty": ["litreview certainty export", "litreview certainty adjudicate"],
}


def test_every_status_step_is_a_button():
    for stage, steps in STATUS_STEPS.items():
        for step in steps:
            assert A.next_action(stage, step) is not None, (stage, step)


def test_action_arguments():
    add = next(a for a in A.for_stage("identification") if a.key == "search-add")
    argv = add.argv({"file": "e.ris", "source": "Embase", "round": 1, "date": "2027-01-10", "query": "a AND b",
                     "other": ""})
    assert argv == ["search", "add", "e.ris", "--source", "Embase", "--round", "1", "--date", "2027-01-10",
                    "--query", "a AND b"]
    with pytest.raises(ValueError, match="required"):
        add.argv({"file": "", "source": "Embase", "round": 1, "date": "x", "query": "q"})
    run = next(a for a in A.for_stage("abstract") if a.key == "screen-run-abstract")
    assert run.argv({"force": True}) == ["screen", "run", "abstract", "--force"]
    assert run.argv({"force": False}) == ["screen", "run", "abstract"]
    up = next(a for a in A.for_stage("retrieval") if a.key == "fulltext-upload-folder")
    assert up.argv({"folder": "/x/pdfs"}) == ["fulltext", "upload-folder", "/x/pdfs"]
    assert A.IMPORT.argv({"files": ["a.csv", "b.csv"]}) == ["import", "a.csv", "b.csv"]


@pytest.fixture
def qt(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets", reason="PySide6 cannot load here", exc_type=ImportError)
    app = widgets.QApplication.instance() or widgets.QApplication([])
    warnings = []
    monkeypatch.setattr(widgets.QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(widgets.QMessageBox, "information", lambda *a: warnings.append(a[-1]))
    return app, warnings


def wait(app, w, timeout=30):
    end = time.time() + timeout
    while w._thread is not None and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def test_window_runs_commands_and_shows_the_stages(qt, tmp_path, monkeypatch):
    app, warnings = qt
    from lit_review.cli import main
    from lit_review.gui.app import Window
    monkeypatch.setenv("HOME", str(tmp_path))  # QSettings away from the user's
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    root = tmp_path / "rev"
    assert main(["init", str(root), "--type", "scoping"]) == 0
    w = Window(root)
    wait(app, w)
    names = [w.stages.item(i).data(0x0100) for i in range(w.stages.count())]
    assert names == ["protocol", "identification", "abstract", "retrieval", "fulltext", "extraction"]  # scoping
    assert "Data charting" in w.stages.item(5).text() and "scoping review" in w.header.text()
    assert "rev" in w.header.text() and w.stages.currentRow() == 0  # protocol: the first stage not done
    from PySide6.QtWidgets import QPushButton
    buttons = [b.text() for b in w.page.widget().findChildren(QPushButton)]
    assert any(b.startswith("▶") for b in buttons)  # the next step is highlighted

    for stage in ("abstract", "fulltext"):
        (root / "protocol" / "prompts" / f"{stage}.md").write_text("Q\n\nI1. ADULTS. x\n\nE1. ANIMALS. x\n")
    w.run_action(next(a for a in A.for_stage("protocol") if a.key == "protocol-lock"))
    wait(app, w)
    wait(app, w)  # the refresh after the command
    assert "$ litreview protocol lock" in w.log.toPlainText() and "locked" in w.log.toPlainText()
    assert dict(w.states)["protocol"].status == "done"

    w.run(["dedup"])  # nothing to deduplicate yet: still fine
    wait(app, w)
    w.run(["calibrate", "new", "abstract"])  # no reviewers set: the error is shown, nothing crashes
    wait(app, w)
    assert warnings and "reviewers" in str(warnings[-1])
    w.close()


def test_gui_command_says_how_to_install(monkeypatch, capsys):
    import builtins

    from lit_review.cli import main
    real = builtins.__import__

    def no_qt(name, *a, **k):
        if name.startswith(("lit_review.gui.app", "PySide6")):
            raise ImportError("no PySide6")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_qt)
    assert main(["gui"]) == 1
    assert "uv sync --extra gui" in capsys.readouterr().err



def test_settings_form_and_the_prompt_files(qt, tmp_path, monkeypatch):
    app, _ = qt
    from lit_review.core.project import Project, init
    from lit_review.gui.app import SettingsDialog, Window
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    p = init(tmp_path / "rev", "scoping")
    # the next step names the protocol and the two prompts: each is a button that opens the file
    step = "edit protocol/protocol.md, protocol/prompts/abstract.md and protocol/prompts/fulltext.md"
    assert [a.opens for a in A.next_actions("protocol", step, "scoping")] == [
        "protocol/protocol.md", "protocol/prompts/abstract.md", "protocol/prompts/fulltext.md"]

    d = SettingsDialog(None, p)
    assert not d.inputs["llm.models.fulltext.judge"][1].isEnabled()  # single by default: model A only
    d.inputs["review.reviewers"][1].setPlainText("Ann\nBen")
    d.inputs["review.adjudicator"][1].setText("Cat")
    d.inputs["llm.strategy.fulltext"][1].setCurrentText("dual")
    assert d.inputs["llm.models.fulltext.judge"][1].isEnabled()
    assert not d.inputs["llm.models.abstract.judge"][1].isEnabled()  # the abstract stage stays single
    d._save()
    cfg = Project.open(p.root).config
    assert cfg.review.reviewers == ["Ann", "Ben"] and cfg.llm.strategy_for("fulltext") == "dual"

    for stage in ("abstract", "fulltext"):
        (p.protocol_dir / "prompts" / f"{stage}.md").write_text("Q\n\nI1. ADULTS. x\n\nE1. ANIMALS. x\n")
    w = Window(p.root)
    wait(app, w)
    from PySide6.QtWidgets import QPushButton
    buttons = [b.text() for b in w.page.widget().findChildren(QPushButton)]
    assert any("prompts/abstract.md" in b for b in buttons) and not any("criteria.md" in b for b in buttons)
    w.run_action(next(a for a in A.for_stage("protocol") if a.key == "protocol-lock"))
    wait(app, w)
    wait(app, w)
    assert dict(w.states)["protocol"].status == "done", w.log.toPlainText()
    assert "Ann, Ben" in w.header.text()
    w.close()
