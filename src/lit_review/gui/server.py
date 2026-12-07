"""The LitReview window in the browser, for the operator: a small server on this computer only
(127.0.0.1) and one page (static/index.html). The stages of the review on the left as `litreview
status` gives them, the selected stage on the right with its state, what it waits for, the next
step (highlighted) and every action of the stage; each action asks for what it needs and runs the
same `litreview` command, with its output in the log at the bottom.

    litreview gui [--project <folder>] [--port 8765] [--no-browser]

Standard library only. Every /api request carries the token the page was served with, and the
Host must be this computer, so another web site cannot drive it.
"""
from __future__ import annotations

import contextlib
import io
import json
import mimetypes
import os
import secrets
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from lit_review.cli import main as cli_main
from lit_review.core import editing as E
from lit_review.core import keys
from lit_review.core.project import CONFIG, REVIEW_TYPES, Project, locate, reviews_home
from lit_review.gui import actions as A
from lit_review.gui import availability
from lit_review.stages import extraction, protocol
from lit_review.workflow import KINDS, status, title

STATIC = Path(__file__).parent / "static"
STATUS_TEXT = {"done": "done", "in-progress": "your turn", "waiting-for-people": "waiting for people",
               "failed": "failed", "blocked": "not yet"}


def _settings_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "litreview" / "gui.json"


def last_project() -> Path | None:
    try:
        p = Path(json.loads(_settings_file().read_text())["project"])
    except (OSError, ValueError, KeyError):
        return None
    return p if (p / CONFIG).exists() else None


def _remember(root: Path) -> None:
    with contextlib.suppress(OSError):
        f = _settings_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"project": str(root)}))


def stage_of(setting: str) -> str:
    """The stage a deviation is about: "stages.abstract.x", "fulltext: ...", "protocol.x",
    "extract run --force"."""
    if setting.startswith("stages."):
        return setting.split(".")[1]
    if setting.startswith("extract"):
        return "extraction"
    return setting.split(":")[0].split(".")[0]


def open_with_system(path: Path) -> None:
    """Opens a file or folder with this computer's default application."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Job:
    """One litreview command at a time, off the request thread; its output grows while it runs."""

    def __init__(self, argv: list[str], shown: list[str], popup: bool):
        self.argv, self.shown, self.popup = argv, shown, popup
        self.out, self.rc, self.running = io.StringIO(), None, True

    def run(self) -> None:
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            try:
                self.rc = cli_main(self.argv)
            except Exception as e:  # noqa: BLE001 (shown to the user, not raised)
                self.rc = 1
                print(f"error: {e}")
        self.running = False

    def json(self) -> dict:
        return {"argv": self.shown, "output": self.out.getvalue(), "running": self.running, "rc": self.rc,
                "popup": self.popup}


def _button(a: A.Action, label: str, primary: bool, off: str | None) -> dict:
    """One button: primary = the next step; off = why it cannot be used now (None: it can)."""
    return {"key": a.key, "label": label, "title": a.label, "primary": primary and not off, "confirm": a.confirm,
            "disabled": off, "kind": "open" if a.opens else "run", "opens": a.opens,
            "help": a.help or ("litreview " + " ".join(a.command) if a.command else a.opens)}


# the types of review the window offers for a new project (the code knows more; only scoping is offered)
OFFERED = {"scoping": "scoping review: maps the evidence on a broad question (JBI, PRISMA-ScR): data charting "
                      "and a descriptive synthesis"}
EDITABLE = {".md", ".toml", ".txt"}  # the project's text files, edited in the page


class App:
    """What the page talks to: the open project, the running command, the forms."""

    def __init__(self, root: Path | None = None):
        self.project: Project | None = None
        self.job: Job | None = None
        self.lock = threading.Lock()
        if root is not None:
            self.open_project(root)

    # --- projects ----------------------------------------------------------------------

    def open_project(self, root: Path) -> None:
        root = Path(root).expanduser().resolve()
        if not (root / CONFIG).exists():
            raise ValueError(f"{root} has no {CONFIG}: not a LitReview project")
        self.project = Project.open(root)
        self.project.folders()
        _remember(root)

    def new_project(self, name: str, kind: str) -> dict:
        if kind not in REVIEW_TYPES:
            raise ValueError("choose the type of review: scoping or systematic")
        if not name.strip():
            raise ValueError("give the review a name")
        root = locate(name.strip()).expanduser().resolve()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = cli_main(["init", str(root), "--type", kind])
        if rc:
            raise ValueError(out.getvalue().strip().splitlines()[-1])
        self.open_project(root)
        return {"output": out.getvalue()}

    # --- the state of the review -------------------------------------------------------

    def state(self) -> dict:
        busy = self.job is not None and self.job.running
        base = {"busy": busy, "types": OFFERED, "home": str(reviews_home())}
        if self.project is None:
            return base | {"project": None}
        if busy:  # the command may be writing the project: the page keeps what it has
            return base | {"project": {"root": str(self.project.root)}, "stale": True}
        p = self.project = Project.open(self.project.root)
        st, kind, cfg = status(p), p.config.review.type, p.config
        stages = []
        for name, s in st.states:
            steps = s.actions if s.status != "done" else []
            per_step = [A.next_actions(name, x.command, kind) for x in steps]
            nexts = [a for acts in per_step for a in acts]
            first = per_step[0] if per_step else []  # the next step; the others are alternatives
            off = availability.disabled(p, name, s)
            groups = []
            for gtitle, note, items in A.groups(name, kind):
                shown = [_button(a, label, a in first, off.get(a.key)) for a, label in items
                         if not a.if_exists or (p.root / a.opens).exists()]
                if shown:
                    groups.append({"title": gtitle, "note": note, "actions": shown})
            listed = A.for_stage(name, kind)
            if extra := [a for a in nexts if a not in listed]:
                groups.append({"title": "Other", "note": "", "actions": [_button(a, a.label, a in first, off.get(a.key))
                                                                         for a in extra]})
            stages.append({
                "name": name, "title": title(p, name), "status": s.status, "status_text": STATUS_TEXT[s.status],
                "message": s.message,
                "next": [{"command": x.command, "why": x.why,
                          "actions": [_button(a, a.label, i == 0, off.get(a.key)) for a in acts]}
                         for i, (x, acts) in enumerate(zip(steps, per_step, strict=True))],
                "groups": groups, "waiting_for": s.waiting_for,
                "details": s.details,
                "deviations": [f"{d.requirement} {d.setting} = {d.value!r}" + (f": {d.note}" if d.note else "")
                               for d in st.deviations if stage_of(d.setting) == name]})
        nxt = st.next
        return base | {"project": {
            "root": str(p.root), "name": p.root.name, "type": kind, "kind": KINDS[kind],
            "reviewers": cfg.review.reviewers, "adjudicator": cfg.review.adjudicator,
            "next": nxt.command if nxt else None, "deviations": len(st.deviations), "stages": stages,
            "inbox": sum(1 for _ in p.inbox.glob("*.csv")) if p.inbox.is_dir() else 0}}

    # --- actions -----------------------------------------------------------------------

    def action(self, stage: str, key: str) -> A.Action:
        kind = self.project.config.review.type
        for a in [*A.for_stage(stage, kind), A.IMPORT, A.REPORT, A.EXPORT]:
            if a.key == key:
                return a
        raise ValueError(f"no action {key!r} in {stage}")

    def form(self, stage: str, key: str) -> dict:
        """What an action asks for, each parameter with its choices."""
        p, a = self.project, self.action(stage, key)
        params = []
        for x in a.params:
            options = None
            if x.kind == "choice":
                options = [[c, c] for c in x.choices]
            elif x.kind == "sheet":
                options = [list(o) for o in A.sheets_to_withdraw(p, x.choices[0])]
            elif x.kind == "search":
                options = [[sid, f"{what}  ({sid})"] for sid, what in
                           (A.searches(p) if x.choices == ("all",) else A.searches_without_strategy(p))]
            elif x.kind == "papers":
                options = [[pid, f"{t[:110]}  ({pid})"] for pid, t in A.papers_without_fulltext(p)]
            elif x.kind == "export":
                options = [[str(f), f.name] for f in A.exports_to_import(p)]
            default = A.default(x)
            if x.name == "round" and (rounds := A.search_rounds(p)):
                default = max(rounds)  # the round searched last; an update search is the next one
            params.append({"name": x.name, "label": x.label, "kind": x.kind, "required": x.required,
                           "help": x.help, "default": default, "options": options})
        return {"key": a.key, "label": a.label, "help": a.help, "confirm": a.confirm, "params": params}

    def run_action(self, stage: str, key: str, values: dict) -> dict:
        a = self.action(stage, key)
        if a.form:
            return {"form": a.form}
        if a.opens:
            path = self.project.root / a.opens
            self.project.folders()
            if a.key == "open-drafting":  # written with the default instructions the first time
                protocol.drafting_file(self.project)
            if a.key == "open-form" and not path.exists():  # the template, to edit before confirming
                path.write_text(extraction.FORM_TEMPLATE)
            if not path.exists():
                raise ValueError(f"{a.opens} does not exist yet: the stage's first command writes a template")
            if path.suffix in EDITABLE:
                return {"edit": a.opens}
            open_with_system(path)
            return {"opened": a.opens}
        return self.start(a.argv(values), popup=True)

    def start(self, argv: list[str], popup: bool = False) -> dict:
        with self.lock:
            if self.job is not None and self.job.running:
                raise ValueError("a command is still running")
            full = (["--project", str(self.project.root)] if self.project else []) + argv
            self.job = Job(full, argv, popup)
            threading.Thread(target=self.job.run, daemon=True).start()
        return {"started": argv}

    def open_path(self, rel: str) -> dict:
        path = (self.project.root / rel).resolve()
        if not path.is_relative_to(self.project.root):
            raise ValueError("outside the project")
        open_with_system(path)
        return {"opened": rel}

    # --- text files edited in the page ----------------------------------------------------

    def _text_file(self, rel: str) -> Path:
        path = (self.project.root / rel).resolve()
        if not path.is_relative_to(self.project.root) or path.suffix not in EDITABLE:
            raise ValueError(f"{rel} cannot be edited here")
        if not path.is_file():
            raise FileNotFoundError(f"{rel} does not exist")
        return path

    def read_file(self, rel: str) -> dict:
        return {"path": rel, "text": self._text_file(rel).read_text(encoding="utf-8")}

    def write_file(self, rel: str, text: str) -> dict:
        """Saves a text file of the project; review.toml only if it is still valid."""
        path = self._text_file(rel)
        if path == self.project.root / CONFIG:
            E.check_config(text)
        path.write_text(text, encoding="utf-8")
        return {"saved": rel}

    # --- the settings form -------------------------------------------------------------

    def settings(self) -> dict:
        p = self.project
        values, defaults, fields = E.read_settings(p), E.default_settings(), E.form_fields(p)
        out = []
        for st in E.settings_for(p):
            out.append({"key": st.key, "label": st.label, "kind": st.kind, "choices": [str(c) for c in st.choices],
                        "labels": list(st.labels),
                        "help": st.help, "group": st.group, "tab": st.tab, "value": values.get(st.key),
                        "default": defaults.get(st.key)})
        field_defaults = {k: {"text": text, "names": None if rule is None else [f.name for f in fields if rule(f)]}
                          for k, (text, rule) in E.FIELD_DEFAULTS.items()}
        return {"kind": KINDS[p.config.review.type], "settings": out, "models": E.model_names(), "key": keys.hint(),
                "fields": [{"name": f.name, "type": f.type, "description": f.description} for f in fields],
                "field_defaults": field_defaults}

    def save_settings(self, values: dict, api_key: str | None = None) -> dict:
        """review.toml; and the AI key when one is given (kept on this computer, not in the project)."""
        changed = E.write_settings(self.project, values)
        if api_key is not None and api_key.strip():
            keys.save(api_key)
            changed.append("AI key")
        return {"changed": changed}


def projects() -> list[dict]:
    """The projects in the projects folder (reviews_home()), for Open project."""
    home = reviews_home()
    out = []
    for d in sorted(home.iterdir() if home.is_dir() else [], key=lambda x: x.name.lower()):
        if (d / CONFIG).exists():
            try:
                kind = KINDS[Project.open(d).config.review.type]
            except Exception:  # noqa: BLE001 (listed, the error shows when it is opened)
                kind = "?"
            out.append({"path": str(d), "name": d.name, "kind": kind})
    return out


def make_handler(app: App, token: str, port_holder: dict):
    page = (STATIC / "index.html").read_text().replace("{{TOKEN}}", token)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # quiet (stderr may belong to a running command)
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):  # the page was closed or reloaded meanwhile
                pass

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, default=str).encode(), "application/json")

        def _host_ok(self) -> bool:
            port = port_holder["port"]
            return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self) -> None:
            if not self._host_ok():
                return self._send(403, b"forbidden", "text/plain")
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                return self._send(200, page.encode(), "text/html; charset=utf-8")
            if url.path.startswith("/files/"):
                return self._file(unquote(url.path[len("/files/"):]))
            if url.path.startswith("/api/"):
                return self._api("GET", url.path, {k: v[0] for k, v in parse_qs(url.query).items()})
            self._send(404, b"not found", "text/plain")

        def do_POST(self) -> None:
            if not self._host_ok():
                return self._send(403, b"forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._json({"error": "not JSON"}, 400)
            self._api("POST", urlparse(self.path).path, body)

        def _file(self, rel: str) -> None:
            """A file of the open project, e.g. the reports (reports/status.html)."""
            if app.project is None:
                return self._send(404, b"no project", "text/plain")
            path = (app.project.root / rel).resolve()
            if not path.is_relative_to(app.project.root) or not path.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if ctype.startswith("text/"):
                ctype += "; charset=utf-8"
            self._send(200, path.read_bytes(), ctype)

        def _api(self, method: str, path: str, data: dict) -> None:
            if self.headers.get("X-LitReview-Token") != token:
                return self._json({"error": "forbidden"}, 403)
            routes = {
                ("GET", "/api/state"): lambda: app.state(),
                ("GET", "/api/job"): lambda: app.job.json() if app.job else None,
                ("GET", "/api/projects"): lambda: {"home": str(reviews_home()), "projects": projects()},
                ("GET", "/api/form"): lambda: app.form(data["stage"], data["key"]),
                ("GET", "/api/settings"): lambda: app.settings(),
                ("POST", "/api/settings"): lambda: app.save_settings(data["values"], data.get("api_key")),
                ("POST", "/api/run"): lambda: app.run_action(data["stage"], data["key"], data.get("values", {})),
                ("POST", "/api/command"): lambda: app.start(list(data["argv"]), popup=bool(data.get("popup"))),
                ("POST", "/api/open"): lambda: app.open_path(data["path"]),
                ("GET", "/api/file"): lambda: app.read_file(data["path"]),
                ("POST", "/api/file"): lambda: app.write_file(data["path"], data["text"]),
                ("POST", "/api/project/open"): lambda: app.open_project(Path(data["path"])) or {"ok": True},
                ("POST", "/api/project/new"): lambda: app.new_project(data.get("name", ""), data.get("type", "")),
            }
            fn = routes.get((method, path))
            if fn is None:
                return self._json({"error": "not found"}, 404)
            needs_project = path not in ("/api/state", "/api/job", "/api/projects", "/api/project/open",
                                         "/api/project/new")
            if needs_project and app.project is None:
                return self._json({"error": "no project open"}, 400)
            try:
                self._json(fn())
            except (ValueError, LookupError, FileExistsError, FileNotFoundError, OSError) as e:
                self._json({"error": str(e)}, 400)

    return Handler


def serve(app: App, port: int = 8765) -> tuple[ThreadingHTTPServer, str]:
    """The server (not yet serving) and its token; port 0 or a port in use: any free port."""
    token, holder = secrets.token_urlsafe(24), {}
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, token, holder))
    except OSError:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token, holder))
    holder["port"] = httpd.server_address[1]
    httpd.daemon_threads = True
    return httpd, token


def main(root: str | None = None, port: int = 8765, browser: bool = True) -> int:
    app = App(locate(root).resolve() if root else last_project())
    httpd, _ = serve(app, port)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"LitReview is open at {url}  (this computer only; Ctrl+C to stop)", flush=True)
    if browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0
