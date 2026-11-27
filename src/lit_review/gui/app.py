"""The LitReview window (PySide6), for the operator: the stages of the review on the left as
`litreview status` gives them, the selected stage on the right with its state, what it waits
for, the next step (highlighted) and every action of the stage; each action asks for what it
needs and runs the same `litreview` command, with its output in the log at the bottom.

    litreview gui [--project <folder>]        (NixOS: nix-shell --run "uv run --extra gui litreview gui")
"""
from __future__ import annotations

import contextlib
import io
import shlex
import sys
from pathlib import Path

from PySide6.QtCore import QDate, QObject, QSettings, QSize, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from lit_review.cli import main as cli_main
from lit_review.core.project import CONFIG, REVIEW_TYPES, Project, reviews_home
from lit_review.gui import actions as A
from lit_review.workflow import KINDS, status, title

TITLE = "LitReview"
COLOURS = {"done": "#2e7d32", "in-progress": "#1565c0", "waiting-for-people": "#8a5a00", "failed": "#c62828",
           "blocked": "#757575"}
TYPE_COLOURS = {"scoping": "#00695c", "systematic": "#6a1b9a"}
STATUS_TEXT = {"done": "done", "in-progress": "your turn", "waiting-for-people": "waiting for people",
               "failed": "failed", "blocked": "not yet"}


class Job(QObject):
    """Runs a function off the window's thread; emits (exit code, output)."""

    done = Signal(int, str, object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self) -> None:
        out = io.StringIO()
        rc, result = 0, None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                result = self.fn()
                if isinstance(result, int):
                    rc = result
            except Exception as e:  # noqa: BLE001 (shown to the user, not raised)
                rc, result = 1, None
                print(f"error: {e}")
        self.done.emit(rc, out.getvalue(), result)


class ActionDialog(QDialog):
    """The parameters of one action, as a form."""

    def __init__(self, parent, project: Project, action: A.Action):
        super().__init__(parent)
        self.setWindowTitle(action.label)
        self.action, self.inputs = action, {}
        lay = QVBoxLayout(self)
        if action.help:
            h = QLabel(action.help)
            h.setWordWrap(True)
            lay.addWidget(h)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)  # a long label puts its field on the next line
        lay.addLayout(form)
        for p in action.params:
            w = self._widget(project, p)
            self.inputs[p.name] = (p, w)
            label = p.label + ("" if p.required or p.kind == "bool" else " (optional)")
            form.addRow("" if p.kind == "bool" else label, w)
            if p.help:
                h = QLabel(f"<small>{p.help}</small>")
                h.setWordWrap(True)
                form.addRow("", h)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Run")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.resize(640, self.sizeHint().height())

    def _widget(self, project: Project, p: A.Param):
        d = A.default(p)
        if p.kind == "multiline":
            w = QPlainTextEdit()
            w.setFixedHeight(110)
            return w
        if p.kind == "int":
            w = QSpinBox()
            w.setRange(0, 1_000_000)
            w.setValue(int(d or 0))
            return w
        if p.kind == "bool":
            return QCheckBox(p.label)
        if p.kind == "choice":
            w = QComboBox()
            w.addItems(list(p.choices))
            return w
        if p.kind == "sheet":
            w = QComboBox()
            for name, what in A.sheets_to_withdraw(project, p.choices[0]):
                w.addItem(what, name)
            return w
        if p.kind == "search":
            w = QComboBox()
            for sid, what in (A.searches(project) if p.choices == ("all",) else A.searches_without_strategy(project)):
                w.addItem(f"{what}  ({sid})", sid)
            return w
        if p.kind == "papers":  # tick several
            w = QListWidget()
            for pid, title in A.papers_without_fulltext(project):
                item = QListWidgetItem(f"{title[:100]}  ({pid})")
                item.setData(Qt.UserRole, pid)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                w.addItem(item)
            w.setMinimumSize(520, 260)
            return w
        if p.kind == "date":
            if not p.required:  # optional: a calendar that is used only when ticked
                row, use = QWidget(), QCheckBox("limit")
                cal = QDateEdit(QDate.currentDate())
                cal.setCalendarPopup(True)
                cal.setDisplayFormat("yyyy-MM-dd")
                cal.setEnabled(False)
                use.toggled.connect(cal.setEnabled)
                h = QHBoxLayout(row)
                h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(use)
                h.addWidget(cal, 1)
                row.use, row.cal = use, cal
                return row
            w = QDateEdit(QDate.fromString(str(d), "yyyy-MM-dd") if d else QDate.currentDate())
            w.setCalendarPopup(True)
            w.setDisplayFormat("yyyy-MM-dd")
            return w
        if p.kind in ("file", "files", "folder"):
            row, edit = QWidget(), QLineEdit()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            btn = QPushButton("Choose…")
            start = str(project.inbox if p.kind == "files" else project.root)

            def choose():
                if p.kind == "files":
                    paths, _ = QFileDialog.getOpenFileNames(self, p.label, start, p.filter)
                    edit.setText(" ".join(shlex.quote(x) for x in paths))
                elif p.kind == "folder":
                    if path := QFileDialog.getExistingDirectory(self, p.label, start):
                        edit.setText(path)
                else:
                    path, _ = QFileDialog.getOpenFileName(self, p.label, start, p.filter)
                    if path:
                        edit.setText(path)
            btn.clicked.connect(choose)
            edit.setMinimumWidth(320)
            h.addWidget(edit, 1)
            h.addWidget(btn)
            row.edit = edit
            return row
        w = QLineEdit()
        if d:
            w.setText(str(d))
        return w

    def values(self) -> dict:
        out = {}
        for name, (p, w) in self.inputs.items():
            if p.kind == "multiline":
                out[name] = w.toPlainText().strip()
            elif p.kind == "int":
                out[name] = w.value()
            elif p.kind == "bool":
                out[name] = w.isChecked()
            elif p.kind == "choice":
                out[name] = w.currentText()
            elif p.kind == "papers":
                out[name] = [w.item(i).data(Qt.UserRole) for i in range(w.count())
                             if w.item(i).checkState() == Qt.Checked]
            elif p.kind in ("search", "sheet"):
                out[name] = w.currentData() or ""
            elif p.kind == "date":
                if hasattr(w, "use"):  # optional date: only when ticked
                    out[name] = w.cal.date().toString("yyyy-MM-dd") if w.use.isChecked() else ""
                else:
                    out[name] = w.date().toString("yyyy-MM-dd")
            elif p.kind == "files":
                out[name] = shlex.split(w.edit.text())
            elif p.kind in ("file", "folder"):
                out[name] = w.edit.text().strip()
            else:
                out[name] = w.text().strip()
        return out


class NewReviewDialog(QDialog):
    """A new review: its name (or folder) and, first of all, its type."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("New review")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Which type of review?</b> It decides the stages, the protocol template and "
                             "the reporting guideline."))
        self.kinds = {}
        for kind, text in REVIEW_TYPES.items():
            name, _, rest = text.partition(": ")
            b = QRadioButton(name[0].upper() + name[1:])
            b.setStyleSheet("font-weight:600")
            d = QLabel(rest[0].upper() + rest[1:] + ".")
            d.setWordWrap(True)
            d.setContentsMargins(24, 0, 0, 8)
            lay.addWidget(b)
            lay.addWidget(d)
            self.kinds[kind] = b
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. agentic-ai-2027")
        form.addRow("Name:", self.name)
        form.addRow("", QLabel(f"<small>Created in {reviews_home()}; or give a full path.</small>"))
        lay.addLayout(form)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Create")
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.resize(560, self.sizeHint().height())

    def kind(self) -> str | None:
        return next((k for k, b in self.kinds.items() if b.isChecked()), None)

    def _accept(self) -> None:
        if self.kind() is None:
            QMessageBox.warning(self, TITLE, "Choose the type of review: scoping or systematic.")
        elif not self.name.text().strip():
            QMessageBox.warning(self, TITLE, "Give the review a name.")
        else:
            self.accept()


class FieldPicker(QWidget):
    """Fields of the extraction form for a table or the charts: "Use the default" (the list shows
    the fields the default takes, greyed), or the fields ticked by hand."""

    changed = Signal()

    def __init__(self, fields, default_text: str):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.use_default = QCheckBox(f"Use the default: {default_text}")
        self.list = QListWidget()
        for f in fields:
            item = QListWidgetItem(f"{f.name}  ({f.type})  {f.description[:90]}")
            item.setData(Qt.UserRole, f.name)
            item.setToolTip(f.description)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.list.addItem(item)
        self.list.setFixedHeight(min(240, 24 * max(len(fields), 2) + 8))
        lay.addWidget(self.use_default)
        lay.addWidget(self.list)
        self.default_names: list[str] = []
        self.use_default.toggled.connect(self._mode)
        self.list.itemChanged.connect(lambda *_: self.use_default.isChecked() or self.changed.emit())

    def _tick(self, names) -> None:
        self.list.blockSignals(True)
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setCheckState(Qt.Checked if it.data(Qt.UserRole) in names else Qt.Unchecked)
        self.list.blockSignals(False)

    def _mode(self, default: bool) -> None:
        self.list.setEnabled(not default)
        if default:
            self._tick(self.default_names)
        self.changed.emit()

    def set_default_names(self, names: list[str]) -> None:
        """The fields the default takes (shown ticked while the default is used)."""
        self.default_names = names
        if self.use_default.isChecked():
            self._tick(names)

    def set_value(self, names: list[str]) -> None:
        have = {self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())}
        for n in names:  # a field the form no longer has stays visible (to untick, or fix the form)
            if n not in have:
                item = QListWidgetItem(f"{n}  (not in the extraction form)")
                item.setData(Qt.UserRole, n)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                self.list.addItem(item)
        self.use_default.blockSignals(True)
        self.use_default.setChecked(not names)
        self.use_default.blockSignals(False)
        self.list.setEnabled(bool(names))
        self._tick(names or self.default_names)

    def value(self) -> list[str]:
        """[] while the default is used, else the ticked fields in the form's order."""
        if self.use_default.isChecked():
            return []
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]


class SettingsDialog(QDialog):
    """The settings of review.toml as a form, one tab per part of the review. Each field shows its
    default and is marked when it differs; a tab's defaults can be restored. Saving writes only the
    settings that changed and keeps the file's comments and everything else."""

    def __init__(self, parent, project: Project):
        super().__init__(parent)
        from lit_review.core import editing as E
        self.project = project
        self.setWindowTitle("Review settings")
        lay = QVBoxLayout(self)
        note = QLabel(f"<b>{KINDS[project.config.review.type]}</b>. Saved in review.toml (its comments and anything "
                      "else in it are kept). A setting that differs from its default is marked <span style='color:"
                      "#8a5a00'>●</span>; one weaker than the guidelines is listed as a deviation in the status.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.values_now, self.defaults, models = E.read_settings(project), E.default_settings(), E.model_names()
        self.fields = E.form_fields(project)  # the extraction form's fields, for the tables and charts
        self.inputs: dict[str, tuple] = {}
        pages: dict[str, QVBoxLayout] = {}
        group: dict[str, str] = {}
        for st in E.settings_for(project):
            if st.tab not in pages:
                body = QWidget()
                pages[st.tab] = QVBoxLayout(body)
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setWidget(body)
                self.tabs.addTab(scroll, st.tab)
            form = pages[st.tab]
            if group.get(st.tab) != st.group:
                group[st.tab] = st.group
                form.addWidget(QLabel(f"<h3>{_esc(st.group)}</h3>"))
            label = QLabel()
            label.setWordWrap(True)
            form.addWidget(label)
            if st.kind == "fields" and not self.fields:
                form.addWidget(QLabel("<small>No extraction form yet: write protocol/extraction_form.md (Data "
                                      "charting / extraction stage) and its fields appear here.</small>"))
            w = self._widget(st, self.values_now.get(st.key), models, self.fields)
            if isinstance(w, FieldPicker):
                w.set_default_names(self._field_default(st.key)[1])
                w.set_value(self.values_now.get(st.key) or [])
            form.addWidget(w)
            if st.help:
                h = QLabel(f"<small>{_esc(st.help)}</small>")
                h.setWordWrap(True)
                form.addWidget(h)
            self.inputs[st.key] = (st, w, label)
            self._changed(st.key)
            self._signal(w).connect(lambda *_, k=st.key: self._changed(k))
            if st.key == "synthesis.figures":
                def follow(*_):
                    self.inputs["synthesis.figures"][1].set_default_names(self._field_default("synthesis.figures")[1])
                    self._changed("synthesis.figures")
                self._signal(self.inputs["synthesis.summarize"][1]).connect(follow)
        for tab, form in pages.items():
            reset = QPushButton(f"Restore the defaults of this tab ({tab})")
            reset.clicked.connect(lambda _=False, t=tab: self.restore(t))
            form.addWidget(reset)
            form.addStretch(1)
        for task in ("abstract", "fulltext", "extraction"):
            strategy = self.inputs[f"llm.strategy.{task}"][1]
            strategy.currentTextChanged.connect(lambda v, task=task: self._strategy(task, v))
            self._strategy(task, strategy.currentText())
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.resize(780, 760)

    @staticmethod
    def _widget(st, v, models, fields=()):
        if st.kind == "fields":  # the form's fields, or the default
            from lit_review.core import editing as E
            return FieldPicker(fields, E.FIELD_DEFAULTS[st.key][0])
        if st.kind == "names":
            w = QPlainTextEdit("\n".join(v or []))
            w.setFixedHeight(64)
        elif st.kind == "bool":
            w = QCheckBox("yes")
        elif st.kind in ("choice", "model") or (st.kind == "int" and st.choices):
            w = QComboBox()
            w.setEditable(st.kind == "model")
            w.addItems([str(x) for x in st.choices] or models)
        elif st.kind == "int":
            w = QSpinBox()
            w.setRange(0, 100_000)
        elif st.kind == "float":
            w = QDoubleSpinBox()
            w.setRange(0.0, 1.0)
            w.setDecimals(2)
            w.setSingleStep(0.05)
        else:
            w = QLineEdit()
        SettingsDialog._set(st, w, v)
        return w

    @staticmethod
    def _set(st, w, v) -> None:
        if st.kind == "fields":
            w.set_value(list(v or []))
        elif st.kind == "names":
            w.setPlainText("\n".join(v or []))
        elif st.kind == "bool":
            w.setChecked(bool(v))
        elif isinstance(w, QComboBox):
            w.setCurrentText("" if v is None else str(v))
        elif isinstance(w, QSpinBox):
            w.setValue(int(v or 0))
        elif isinstance(w, QDoubleSpinBox):
            w.setValue(float(v or 0))
        else:
            w.setText(str(v or ""))

    @staticmethod
    def _get(st, w):
        if st.kind == "fields":
            return w.value()
        if st.kind == "names":
            return [x.strip() for x in w.toPlainText().replace(",", "\n").splitlines() if x.strip()]
        if st.kind == "bool":
            return w.isChecked()
        if isinstance(w, QComboBox):
            return int(w.currentText()) if st.kind == "int" else w.currentText()
        if isinstance(w, (QSpinBox, QDoubleSpinBox)):
            return round(w.value(), 4)
        return w.text().strip()

    @staticmethod
    def _signal(w):
        if isinstance(w, FieldPicker):
            return w.changed
        if isinstance(w, QPlainTextEdit):
            return w.textChanged
        if isinstance(w, QCheckBox):
            return w.toggled
        if isinstance(w, QComboBox):
            return w.currentTextChanged
        if isinstance(w, (QSpinBox, QDoubleSpinBox)):
            return w.valueChanged
        return w.textChanged

    def _changed(self, key: str) -> None:
        """The label: the setting, its default, and a mark when the value differs from it."""
        st, w, label = self.inputs[key]
        d = self.defaults.get(key)
        shown = ", ".join(d) if isinstance(d, list) else ("yes" if d is True else "no" if d is False else d)
        if st.kind == "fields":
            names = self._field_default(key)[1]
            shown = self._field_default(key)[0] + (f" ({len(names)} fields)" if names else "")
        differs = self._get(st, w) != (round(d, 4) if isinstance(d, float) else d)
        mark = " <span style='color:#8a5a00'>● differs from the default</span>" if differs else ""
        label.setText(f"<b>{_esc(st.label)}</b> <small>(default: {_esc(str(shown if shown not in (None, '') else 'empty'))})"
                      f"</small>{mark}")

    def _field_default(self, key: str) -> tuple[str, list[str]]:
        """What an empty list of fields stands for, and the fields that are."""
        from lit_review.core import editing as E
        text, rule = E.FIELD_DEFAULTS[key]
        if rule is None:  # the charts: the summary table's fields
            st, w, _ = self.inputs.get("synthesis.summarize", (None, None, None))
            chosen = self._get(st, w) if w is not None else []
            names = chosen or [f.name for f in self.fields if E.FIELD_DEFAULTS["synthesis.summarize"][1](f)]
        else:
            names = [f.name for f in self.fields if rule(f)]
        return text, names

    def restore(self, tab: str) -> None:
        for key, (st, w, _) in self.inputs.items():
            if st.tab == tab:
                self._set(st, w, self.defaults.get(key))
                self._changed(key)

    def _strategy(self, task: str, value: str) -> None:  # single: only model A of that task is used
        for key, (_, w, _) in self.inputs.items():
            if key.startswith(f"llm.models.{task}.") and key.endswith(("reviewer_b", "extractor_b", "judge")):
                w.setEnabled(value == "dual")

    def values(self) -> dict:
        return {key: self._get(st, w) for key, (st, w, _) in self.inputs.items()}

    def _save(self) -> None:
        from lit_review.core import editing as E
        try:
            self.changed = E.write_settings(self.project, self.values())
        except ValueError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return
        self.accept()


FORMS = {"settings": SettingsDialog}


class Window(QMainWindow):
    def __init__(self, root: Path | None = None):
        super().__init__()
        self.settings = QSettings("LitReview", "LitReview")
        self.project: Project | None = None
        self.states: list = []
        self.deviations: list = []
        self._thread: QThread | None = None
        self.setWindowTitle(TITLE)
        self.resize(1200, 820)
        self._build()
        root = root or (Path(self.settings.value("project")) if self.settings.value("project") else None)
        if root and (root / CONFIG).exists():
            self.open_project(root)
        else:
            self._welcome()

    # --- layout ------------------------------------------------------------------------

    def _build(self) -> None:
        bar = QToolBar("Main")
        bar.setMovable(False)
        self.addToolBar(bar)
        for label, fn in (("New project…", self.new_project), ("Open project…", self.choose_project),
                          ("Refresh", self.refresh), (None, None),
                          ("Import returned sheets…", lambda: self.run_action(A.IMPORT)),
                          ("Sheets to send", lambda: self.open_path(self.project.outbox)),
                          ("Returned sheets", lambda: self.open_path(self.project.inbox)), (None, None),
                          ("Reports", self.reports), ("Export results", self.export), (None, None),
                          ("Review settings…", lambda: self.edit("settings")),
                          ("Project folder", lambda: self.open_path(self.project.root))):
            if label is None:
                bar.addSeparator()
                continue
            act = QAction(label, self)
            act.triggered.connect(fn)
            bar.addAction(act)
            if label not in ("New project…", "Open project…"):
                act.setData("needs-project")
        self.toolbar = bar

        self.header = QLabel()
        self.header.setTextFormat(Qt.RichText)
        self.header.setContentsMargins(10, 6, 10, 6)
        self.stages = QListWidget()
        self.stages.setMinimumWidth(260)
        self.stages.currentRowChanged.connect(self.show_stage)
        self.page = QScrollArea()
        self.page.setWidgetResizable(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("monospace", 9))
        self.log.setPlaceholderText("Command output appears here.")

        top = QSplitter(Qt.Horizontal)
        top.addWidget(self.stages)
        top.addWidget(self.page)
        top.setStretchFactor(1, 1)
        split = QSplitter(Qt.Vertical)
        split.addWidget(top)
        split.addWidget(self.log)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        self.split = split
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.header)
        v.addWidget(split)
        self.setCentralWidget(central)

    def _welcome(self) -> None:
        self.header.setText("<b>No project open.</b> Create a new review or open an existing project folder.")
        self._enable(False)

    def _enable(self, on: bool) -> None:
        for act in self.toolbar.actions():
            if act.data() == "needs-project":
                act.setEnabled(on and self.project is not None)
        self.stages.setEnabled(on)
        self.page.setEnabled(on)

    # --- projects ----------------------------------------------------------------------

    def new_project(self) -> None:
        dlg = NewReviewDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        kind = dlg.kind()
        from lit_review.core.project import locate
        root = locate(dlg.name.text().strip()).expanduser().resolve()
        self.run(["init", str(root), "--type", kind], then=lambda rc: rc == 0 and self.open_project(root))

    def choose_project(self) -> None:
        start = str(self.project.root.parent if self.project else reviews_home())
        path = QFileDialog.getExistingDirectory(self, "Open a project folder (with review.toml)", start)
        if path:
            if not (Path(path) / CONFIG).exists():
                QMessageBox.warning(self, TITLE, f"{path} has no {CONFIG}: not a LitReview project.")
                return
            self.open_project(Path(path))

    def open_project(self, root: Path) -> None:
        try:
            self.project = Project.open(root.resolve())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, TITLE, str(e))
            return
        self.settings.setValue("project", str(self.project.root))
        self.setWindowTitle(f"{TITLE} — {self.project.root.name}")
        self.refresh()

    # --- running -----------------------------------------------------------------------

    def _start(self, fn, then) -> None:
        if self._thread is not None:
            return
        self._enable(False)
        self.statusBar().showMessage("Working…")
        self._thread, self._job, self._then = QThread(), Job(fn), then
        self._job.moveToThread(self._thread)
        self._thread.started.connect(self._job.run)
        self._job.done.connect(self._finished)  # a method of the window: runs on the window's thread
        self._thread.start()

    def _finished(self, rc: int, out: str, result) -> None:
        self._thread.quit()
        self._thread.wait()
        self._thread = None
        self.statusBar().clearMessage()
        self._enable(True)
        self._then(rc, out, result)

    def run(self, argv: list[str], then=None, popup: bool = False) -> None:
        """A litreview command, its output in the log (popup: also in a window when it succeeds);
        the stages are refreshed afterwards."""
        full = (["--project", str(self.project.root)] if self.project and argv[0] != "init" else []) + argv
        self.log.appendPlainText("$ litreview " + " ".join(shlex.quote(a) for a in argv))

        def after(rc, out, _):
            self.log.appendPlainText(out.rstrip() or ("done" if rc == 0 else "failed"))
            self.log.appendPlainText("")
            if rc:
                QMessageBox.warning(self, TITLE, out.strip().splitlines()[-1] if out.strip() else "The command failed.")
            elif popup:
                self._show_result(out)
            if then:
                then(rc)
            if self.project:
                self.refresh()
        self._start(lambda: cli_main(full), after)

    def run_action(self, action: A.Action) -> None:
        if self.project is None:
            return
        if action.form:
            self.edit(action.form)
            return
        if action.opens:
            path = self.project.root / action.opens
            if not path.exists():
                QMessageBox.information(self, TITLE, f"{action.opens} does not exist yet: the stage's first "
                                                     "command writes a template.")
                return
            self.open_path(path)
            return
        if action.confirm and QMessageBox.question(self, TITLE, action.confirm) != QMessageBox.Yes:
            return
        values = {}
        if action.params:
            dlg = ActionDialog(self, self.project, action)
            if dlg.exec() != QDialog.Accepted:
                return
            values = dlg.values()
        try:
            argv = action.argv(values)
        except ValueError as e:
            QMessageBox.warning(self, TITLE, str(e))
            return
        self.run(argv, popup=True)

    def _show_result(self, out: str) -> None:
        """What a command did, in a window; when it wrote sheets, a button opens sheets/outbox."""
        text = out.strip() or "Done."
        if "sheets/outbox" not in text:
            QMessageBox.information(self, TITLE, text)
            return
        buttons = QMessageBox.Open | QMessageBox.Ok
        if QMessageBox.information(self, TITLE, text, buttons, QMessageBox.Ok) == QMessageBox.Open:
            self.open_path(self.project.root / "sheets" / "outbox")

    def refresh(self) -> None:
        if self.project is None:
            return
        root = self.project.root

        def work():
            p = Project.open(root)
            return p, status(p)

        def after(rc, out, result):
            if rc or result is None:
                self.log.appendPlainText(out)
                QMessageBox.warning(self, TITLE, out.strip().splitlines()[-1] if out.strip() else "status failed")
                return
            self.project, st = result
            self.states, self.deviations = st.states, st.deviations
            cfg = self.project.config
            nxt = st.next
            self.header.setText(
                f"<b>{self.project.root.name}</b> · <span style='background:{TYPE_COLOURS[cfg.review.type]}; "
                f"color:white'>&nbsp;{KINDS[cfg.review.type]}&nbsp;</span> · reviewers: "
                f"{', '.join(cfg.review.reviewers) or '(none set)'} · adjudicator: {cfg.review.adjudicator or '(none)'}"
                f"<br>Next: <b>{nxt.command if nxt else 'nothing to do'}</b>"
                + (f" · <span style='color:#8a5a00'>{len(self.deviations)} deviations</span>" if self.deviations else ""))
            names = [n for n, _ in self.states]
            keep = self.stages.currentItem().data(Qt.UserRole) if self.stages.currentItem() else None
            self.stages.blockSignals(True)
            self.stages.clear()
            for name, s in self.states:
                item = QListWidgetItem(f"●  {title(self.project, name)}\n     {STATUS_TEXT[s.status]}")
                item.setSizeHint(QSize(240, 46))
                item.setData(Qt.UserRole, name)
                item.setToolTip(s.message)
                item.setForeground(_colour(s.status))
                self.stages.addItem(item)
            self.stages.blockSignals(False)
            first = next((i for i, (_, s) in enumerate(self.states) if s.status != "done"), 0)
            self.stages.setCurrentRow(names.index(keep) if keep in names else first)
            self.show_stage(self.stages.currentRow())
        self._start(work, after)

    # --- the stage page ----------------------------------------------------------------

    def show_stage(self, row: int) -> None:
        if row < 0 or row >= len(self.states):
            return
        name, s = self.states[row]
        w = QWidget()
        v = QVBoxLayout(w)
        kind = self.project.config.review.type
        head = QLabel(f"<h2>{title(self.project, name)}</h2><p style='color:{COLOURS[s.status]}'>"
                      f"<b>{STATUS_TEXT[s.status]}</b>: {_esc(s.message)}</p>")
        head.setWordWrap(True)
        v.addWidget(head)
        nexts = ([a for x in s.actions for a in A.next_actions(name, x.command, kind)]
                 if s.status != "done" else [])
        if s.status != "done" and s.actions:
            hint = QLabel("<b>Next:</b> " + "<br>".join(_esc(x.command + (f" ({x.why})" if x.why else ""))
                                                       for x in s.actions))
            hint.setWordWrap(True)
            v.addWidget(hint)
        # the buttons in the stage's rows of related actions, in the order they are used; the next step is
        # marked in place
        rows = [[a for a in row if not a.if_exists or (self.project.root / a.opens).exists()]
                for row in A.rows(name, kind)]
        listed = A.for_stage(name, kind)
        extra = [a for a in nexts if a not in listed]
        rows += [extra[i:i + 2] for i in range(0, len(extra), 2)]
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        for i, line in enumerate(r for r in rows if r):
            for j, a in enumerate(line):
                b = self._button(a.label, lambda _=False, a=a: self.run_action(a), primary=a in nexts)
                b.setToolTip(a.help or ("litreview " + " ".join(a.command) if a.command else a.opens))
                grid.addWidget(b, i, j)
        v.addLayout(grid)
        if s.waiting_for:
            wl = QLabel("<b>Waiting for these sheets to come back</b> (send them from sheets/outbox; put the "
                        "filled ones in sheets/inbox, then Import):<br>" + "<br>".join(_esc(x) for x in s.waiting_for))
            wl.setWordWrap(True)
            v.addWidget(wl)
            v.addWidget(self._button("Open sheets to send", lambda: self.open_path(self.project.outbox)))
        if s.details:
            d = QLabel("<b>Details</b><br>" + "<br>".join(_esc(x) for x in s.details))
            d.setWordWrap(True)
            d.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.addWidget(d)
        devs = [d for d in self.deviations if _stage_of(d.setting) == name]
        if devs:
            dl = QLabel("<b>Deviations</b> (justify in the Methods or fix):<br>" + "<br>".join(
                _esc(f"{d.requirement} {d.setting} = {d.value!r}" + (f": {d.note}" if d.note else "")) for d in devs))
            dl.setWordWrap(True)
            dl.setStyleSheet("color:#8a5a00")
            v.addWidget(dl)
        v.addStretch(1)
        self.page.setWidget(w)

    def _button(self, label: str, fn, primary: bool = False) -> QPushButton:
        b = QPushButton(("▶  " if primary else "") + label)
        b.clicked.connect(fn)
        b.setMinimumHeight(30)
        if primary:
            b.setStyleSheet("text-align:left; font-weight:600; background:#1565c0; color:white; border-radius:4px; "
                            "padding:4px 10px")
        else:
            b.setStyleSheet("text-align:left; padding:4px 10px")
        return b

    # --- forms -------------------------------------------------------------------------

    def edit(self, form: str) -> None:
        """A protocol file as a form; the stages are refreshed after a save."""
        if self.project is None:
            return
        dlg = FORMS[form](self, self.project)
        if dlg.exec() == QDialog.Accepted:
            what = {"settings": "review.toml"}
            changed = getattr(dlg, "changed", None)
            self.log.appendPlainText(f"saved {what[form]}" + (f": {', '.join(changed)}" if changed else "")
                                     + ("" if changed is None or changed else " (nothing changed)") + "\n")
            self.refresh()

    # --- reports and files -------------------------------------------------------------

    def reports(self) -> None:
        self.run(["report"], then=lambda rc: rc == 0 and self.open_path(self.project.reports / "status.html"))

    def export(self) -> None:
        self.run(["export"], then=lambda rc: rc == 0 and self.open_path(self.project.root / "results"))

    def open_path(self, path: Path) -> None:
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _stage_of(setting: str) -> str:
    """The stage a deviation is about: "stages.abstract.x", "fulltext: ...", "protocol.x",
    "extract run --force"."""
    if setting.startswith("stages."):
        return setting.split(".")[1]
    if setting.startswith("extract"):
        return "extraction"
    return setting.split(":")[0].split(".")[0]


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _colour(status: str):
    from PySide6.QtGui import QColor
    return QColor(COLOURS[status])


def main(root: str | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(TITLE)
    from lit_review.core.project import locate
    w = Window(locate(root).resolve() if root else None)
    w.show()
    w.split.setSizes([w.height() - 190, 130])  # the log small, the stages large
    return app.exec()
