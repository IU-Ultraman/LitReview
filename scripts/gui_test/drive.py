"""Drives the LitReview web window like a person: clicks the buttons, fills the forms, waits for
each command and takes screenshots. Used by run.py."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent


class UI:
    def __init__(self, port: int, shots: Path, chromium: str | None = None):
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(**({"executable_path": chromium} if chromium else {}))
        self.page = self.browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        self.errors: list[str] = []
        self.page.on("console", lambda m: m.type == "error" and self.errors.append(m.text))
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.url = f"http://127.0.0.1:{port}/"
        self.page.goto(self.url)
        self.page.wait_for_timeout(1200)
        self.shots = shots
        shots.mkdir(parents=True, exist_ok=True)

    def close(self):
        self.browser.close()
        self.pw.stop()

    # --- looking -------------------------------------------------------------------------
    def shot(self, name: str) -> Path:
        path = self.shots / f"{name}.png"
        self.page.wait_for_timeout(300)
        self.page.screenshot(path=str(path))
        return path

    def modal_open(self) -> bool:
        return self.page.locator(".modal").count() > 0

    def modal_text(self) -> str:
        return self.page.locator(".modal").last.inner_text() if self.modal_open() else ""

    def modal_button(self, label: str):
        self.page.locator(".modal").last.locator(".foot button", has_text=re.compile(f"^{re.escape(label)}$")).click()
        self.page.wait_for_timeout(300)

    def close_modals(self):
        while self.modal_open():
            foot = self.page.locator(".modal").last.locator(".foot button")
            labels = [foot.nth(i).inner_text() for i in range(foot.count())]
            self.modal_button("OK" if "OK" in labels else "Cancel" if "Cancel" in labels else labels[-1])

    def message(self) -> str:
        return self.page.locator("#page .msg").inner_text()

    # --- doing ---------------------------------------------------------------------------
    def stage(self, title: str):
        """Reloads the page (it then sees files dropped in the folders) and selects a stage."""
        self.page.reload()
        self.page.wait_for_timeout(1200)
        self.page.locator("#side .step", has_text=title).first.click()
        self.page.wait_for_timeout(300)

    def tool(self, act: str):
        self.page.locator(f"#top [data-act={act}]").click()
        self.page.wait_for_timeout(500)

    def enabled(self, label: str) -> bool:
        b = self.page.locator("#page button.act", has_text=label)
        return b.count() > 0 and not b.first.is_disabled()

    def button(self, label: str):
        b = self.page.locator("#page button.act", has_text=label).first
        if b.is_disabled():
            raise RuntimeError(f"{label!r} is greyed out: {b.get_attribute('title')}")
        return b

    def fill(self, values: dict):
        """Fills the open form: the start of a field's label -> its value (a list for papers)."""
        m = self.page.locator(".modal").last
        for label, value in values.items():
            name = self.page.locator("label.name", has_text=re.compile("^" + re.escape(label)))
            f = m.locator(".field", has=name).first
            if f.locator("select").count():
                f.locator("select").select_option(label=str(value))
            elif f.locator("textarea").count():
                f.locator("textarea").fill(value)
            elif f.locator("input[type=checkbox]").count() > 1:  # a list of papers: "12. " starts each label
                for v in value:
                    f.locator("label", has_text=v).locator("input").check()
            else:
                f.locator("input").fill(str(value))

    def act(self, label: str, values: dict | None = None, form_shot: str | None = None) -> str:
        """Clicks an action, answers its confirmation and form, waits for the command; returns the
        text of the result window (left open: close_modals)."""
        self.button(label).click()
        self.page.wait_for_timeout(500)
        if self.modal_open() and "Continue" in self.modal_text():
            self.modal_button("Continue")
            self.page.wait_for_timeout(500)
        if self.modal_open() and self.page.locator(".modal .foot button", has_text="Run").count():
            if values:
                self.fill(values)
            if form_shot:
                self.shot(form_shot)
            self.modal_button("Run")
        self.wait_job()
        return self.modal_text()

    def wait_job(self, timeout_s: int = 3600):
        self.page.wait_for_timeout(800)
        self.page.wait_for_function("document.querySelector('#busy').style.display === 'none'",
                                    timeout=timeout_s * 1000)
        self.page.wait_for_timeout(800)

    def edit_file(self, label: str, text: str | None = None, shot: str | None = None):
        """An Edit … button: the editor in the page; replaces the text when given and saves."""
        self.button(label).click()
        self.page.wait_for_timeout(800)
        if text is not None:
            self.page.locator("textarea.editor").fill(text)
        if shot:
            self.page.locator("textarea.editor").evaluate("t => t.scrollTop = 0")
            self.shot(shot)
        self.modal_button("Save" if text is not None else "Cancel")
        self.page.wait_for_timeout(800)

    def import_inbox(self, stage: str, shot: str | None = None) -> str:
        self.stage(stage)
        if self.page.locator("#top [data-act=import]").is_disabled():  # nothing came back
            return "nothing to import"
        self.tool("import")
        self.wait_job()
        out = self.modal_text()
        if shot:
            self.shot(shot)
        self.close_modals()
        return out


def people(project: Path, kit: Path) -> str:
    """The simulated reviewers fill every sheet waiting in sheets/outbox (people.py)."""
    sys.path.insert(0, str(HERE))
    from people import main
    return main(project, kit)
