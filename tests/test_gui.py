"""The GUI: its action catalogue and the web server the page talks to (driven over HTTP, as the
page does)."""
import json
import time
import urllib.error
import urllib.request

import pytest

from lit_review.gui import actions as A

STATUS_STEPS = {  # every next step `litreview status` names (stages/*.py), by stage
    "protocol": ["edit protocol/protocol.md, protocol/prompts/abstract.md and protocol/prompts/fulltext.md",
                 "edit protocol/protocol.md", "litreview protocol draft-prompts",
                 "edit protocol/prompts/abstract.md and protocol/prompts/fulltext.md", "litreview protocol lock"],
    "identification": ['litreview search add --round N --source <db> --query "<strategy>" <export>',
                       "litreview dedup"],
    "abstract": ["litreview calibrate new abstract", "litreview validate new abstract",
                 "litreview validate run-ai abstract", "litreview screen run abstract",
                 "litreview screen export abstract", "litreview adjudicate abstract", "litreview import <filled sheet>"],
    "retrieval": ["litreview fulltext retrieve", "litreview fulltext list", "litreview fulltext upload-folder",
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
    # nothing asks for a file, a folder or to run past a gate: the fixed folders and the gates decide
    for stage in A.STAGE_ROWS:
        for a in A.for_stage(stage):
            assert all(p.kind not in ("file", "files", "folder") and p.name != "force" for p in a.params), a.key
    assert next(a for a in A.for_stage("retrieval") if a.key == "fulltext-upload-folder").argv({}) == [
        "fulltext", "upload-folder"]
    assert A.IMPORT.argv({}) == ["import"]
    assert next(a for a in A.for_stage("abstract") if a.key == "calibrate-abstract").params == ()  # a random draw


class Client:
    """The page's side: the token it was served with, JSON in and out."""

    def __init__(self, app):
        import threading

        from lit_review.gui.server import serve
        self.httpd, self.token = serve(app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def call(self, path, body=None, token=True, host=None):
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode())
        if token:
            req.add_header("X-LitReview-Token", self.token)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"null") if "json" in r.headers["Content-Type"] else r.read()
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null") if "json" in (e.headers["Content-Type"] or "") else None

    def wait(self, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            _, job = self.call("/api/job")
            if not job["running"]:
                return job
            time.sleep(0.02)
        raise TimeoutError

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))  # the last project, away from the user's
    from lit_review.gui import server
    monkeypatch.setattr(server, "open_with_system", lambda path: opened.append(path))
    opened = []
    made = []

    def make(root=None):
        c = Client(server.App(root))
        c.opened = opened
        made.append(c)
        return c
    yield make
    for c in made:
        c.close()


def test_the_page_runs_commands_and_shows_the_stages(client, tmp_path):
    from lit_review.cli import main
    root = tmp_path / "rev"
    assert main(["init", str(root), "--type", "scoping"]) == 0
    c = client(root)
    code, page = c.call("/", token=False)
    assert code == 200 and c.token.encode() in page  # the page carries its token
    _, st = c.call("/api/state")
    assert list(st["types"]) == ["scoping"]  # the window offers scoping reviews only
    p = st["project"]
    assert [s["name"] for s in p["stages"]] == ["protocol", "identification", "abstract", "retrieval", "fulltext",
                                                 "extraction"]  # scoping
    assert p["stages"][5]["title"] == "Data charting" and "scoping review" in p["kind"] and p["name"] == "rev"
    groups = p["stages"][0]["groups"]
    assert [g["title"] for g in groups] == ["Settings", "Protocol and prompts", "Lock"]
    buttons = {b["key"]: b for g in groups for b in g["actions"]}
    assert any(b["primary"] for b in buttons.values())  # the next step is marked
    assert "open-prompt-abstract" in buttons and "open-criteria" not in buttons  # criteria.md: older projects only
    assert "protocol.md first" in buttons["protocol-draft-prompts"]["disabled"]  # nothing to draft from yet

    for stage in ("abstract", "fulltext"):
        (root / "protocol" / "prompts" / f"{stage}.md").write_text("Q\n\nI1. ADULTS. x\n\nE1. ANIMALS. x\n")
    code, r = c.call("/api/run", {"stage": "protocol", "key": "protocol-lock", "values": {}})
    assert code == 200 and r["started"] == ["protocol", "lock"]
    job = c.wait()
    assert job["rc"] == 0 and "locked" in job["output"] and job["popup"]
    _, st = c.call("/api/state")
    assert st["project"]["stages"][0]["status"] == "done"
    by = {s["name"]: {b["key"]: b for g in s["groups"] for b in g["actions"]} for s in st["project"]["stages"]}
    assert by["protocol"]["protocol-lock"]["disabled"] and by["protocol"]["protocol-amend"]["disabled"]
    assert not by["protocol"]["open-protocol"]["disabled"]  # files can always be opened
    assert "protocol.md first" in by["protocol"]["protocol-draft-prompts"]["disabled"]  # locked: not the reason
    _, r = c.call("/api/run", {"stage": "extraction", "key": "open-form"})
    assert r == {"edit": "protocol/extraction_form.md"}  # the template, written on the first edit
    assert "| Field |" in (root / "protocol" / "extraction_form.md").read_text()
    _, r = c.call("/api/run", {"stage": "protocol", "key": "open-drafting"})
    assert r == {"edit": "protocol/prompts/drafting.md"}  # written with the default the first time
    assert "precision first" in (root / "protocol" / "prompts" / "drafting.md").read_text()
    assert "searches folder" in by["identification"]["search-add"]["disabled"]  # no export there yet
    assert all(b["disabled"] for b in by["abstract"].values())  # blocked: no records yet

    c.call("/api/command", {"argv": ["calibrate", "new", "abstract"]})  # no reviewers set: an error, no crash
    job = c.wait()
    assert job["rc"] == 1 and "reviewers" in job["output"]

    # a text file is edited in the page; review.toml only saved when it is valid; a folder opens outside
    _, r = c.call("/api/run", {"stage": "protocol", "key": "open-protocol"})
    assert r == {"edit": "protocol/protocol.md"}
    _, f = c.call("/api/file?path=protocol/protocol.md")
    assert f["text"] == (root / "protocol" / "protocol.md").read_text()
    _, r = c.call("/api/file", {"path": "protocol/protocol.md", "text": "# My protocol\n"})
    assert r == {"saved": "protocol/protocol.md"} and (root / "protocol" / "protocol.md").read_text() == "# My protocol\n"
    toml = (root / "review.toml").read_text()
    code, r = c.call("/api/file", {"path": "review.toml", "text": "[review]\ntype = 'nonsense'\n"})
    assert code == 400 and "not saved" in r["error"] and (root / "review.toml").read_text() == toml
    for bad in ("../outside.md", "data/records.jsonl"):
        code, _ = c.call("/api/file", {"path": bad, "text": "x"})
        assert code == 400
    _, r = c.call("/api/run", {"stage": "identification", "key": "open-searches"})
    assert r == {"opened": "searches"} and c.opened[-1] == root / "searches"

    # a form with its parameters and choices
    _, f = c.call("/api/form?stage=identification&key=search-add")
    assert [x["name"] for x in f["params"]][:2] == ["file", "source"] and f["params"][0]["kind"] == "export"
    (root / "searches" / "pubmed.nbib").write_text("x")  # the exports to choose from: the searches folder
    _, f = c.call("/api/form?stage=identification&key=search-add")
    assert f["params"][0]["options"] == [[str(root / "searches" / "pubmed.nbib"), "pubmed.nbib"]]
    code, r = c.call("/api/run", {"stage": "identification", "key": "search-add", "values": {"file": ""}})
    assert code == 400 and "required" in r["error"]


def test_the_server_answers_only_this_page(client, tmp_path):
    from lit_review.core.project import init
    p = init(tmp_path / "rev", "scoping")
    (p.reports).mkdir(exist_ok=True)
    (p.reports / "status.html").write_text("<p>hi</p>")
    c = client(p.root)
    assert c.call("/api/state", token=False)[0] == 403  # another site cannot drive it
    assert c.call("/api/state", host="evil.example:80")[0] == 403  # nor through its own host name
    assert c.call("/files/reports/status.html", token=False) == (200, b"<p>hi</p>")
    assert c.call("/files/../../etc/passwd", token=False)[0] == 404  # only the project's files
    assert c.call("/api/ls?path=/")[0] == 404  # no browsing this computer's folders


def test_settings_form_and_projects(client, tmp_path, monkeypatch):
    from lit_review.core.project import Project
    monkeypatch.setenv("LITREVIEW_HOME", str(tmp_path / "home"))
    c = client()
    _, st = c.call("/api/state")
    assert st["project"] is None
    assert c.call("/api/settings")[0] == 400  # no project open
    code, r = c.call("/api/project/new", {"name": "rev", "type": "scoping"})
    assert code == 200, r
    root = tmp_path / "home" / "rev"
    _, d = c.call("/api/settings")
    by_key = {s["key"]: s for s in d["settings"]}
    assert by_key["llm.strategy.fulltext"]["value"] == "single" and by_key["review.reviewers"]["tab"] == "Review"
    assert d["field_defaults"]["synthesis.figures"]["names"] is None  # the charts follow the summary table
    _, r = c.call("/api/settings", {"values": {"review.reviewers": ["Ann", "Ben"], "review.adjudicator": "Cat",
                                               "llm.strategy.fulltext": "dual"}})
    assert set(r["changed"]) == {"review.reviewers", "review.adjudicator", "llm.strategy.fulltext"}
    cfg = Project.open(root).config
    assert cfg.review.reviewers == ["Ann", "Ben"] and cfg.llm.strategy_for("fulltext") == "dual"
    code, r = c.call("/api/settings", {"values": {"stages.abstract.calibration.round_size": "x"}})
    assert code == 400

    # the AI key: on this computer, not in the project
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    _, r = c.call("/api/settings", {"values": {}, "api_key": "sk-or-test-1234"})
    assert r["changed"] == ["AI key"] and "…1234" in c.call("/api/settings")[1]["key"]
    assert "sk-or-test-1234" in (tmp_path / ".config" / "litreview" / "keys.env").read_text()
    assert "sk-or" not in (root / "review.toml").read_text()
    _, ps = c.call("/api/projects")
    assert [x["name"] for x in ps["projects"]] == ["rev"]

    from lit_review.gui.server import last_project
    assert last_project() == root  # opened again next time
    code, r = c.call("/api/project/open", {"path": str(tmp_path)})
    assert code == 400 and "review.toml" in r["error"]
