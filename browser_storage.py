"""S03/S04 browser checks on a disposable local DEMO."""
from contextlib import contextmanager
from pathlib import Path
import json
import shutil
import socket
import subprocess
import tempfile

from playwright.sync_api import expect, sync_playwright

BASE = Path(__file__).resolve().parent


def make(root, *args):
    subprocess.run(["make", "-s", *args], cwd=root, check=True, timeout=20)


@contextmanager
def service(root):
    make(root, "demo")
    try:
        yield
    finally:
        make(root, "stop-demo")


def exercise(root, screenshot=None):
    for path in ("module.json", "run.py", "engine.py", "retention.py", "outbox.py", "domain.py", "Makefile"):
        shutil.copyfile(BASE / path, root / path)
    shutil.copytree(BASE / "web", root / "web")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    meta = json.loads((root / "module.json").read_text())
    meta["port"] = port
    (root / "module.json").write_text(json.dumps(meta))
    url = f"http://127.0.0.1:{port}/"
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
        page = browser.new_page(viewport={"width": 1180, "height": 900})
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: errors.append(str(error)))

        def restrict(route):
            if route.request.url.startswith(url):
                return route.continue_()
            errors.append("external request")
            route.abort()

        page.route("**/*", restrict)
        def click(label):
            page.get_by_role("button", name=label, exact=True).click()
            expect(page.locator("#waiting")).to_be_hidden()
            expect(page.locator("#warning")).to_be_hidden()

        card = page.locator("#storage-result article")

        def verify(level, risks, missing=0):
            expect(card).to_have_count(1)
            expect(card).to_have_attribute("data-level", level)
            expect(card.locator(".risk")).to_have_count(risks)
            expect(card.locator(".unknown")).to_have_count(missing)
            expect(card.locator(".ok")).to_have_count(3 - risks - missing)

        with service(root):
            page.goto(url)
            click("Риски тома")
            click("S03 · Том отключён")
            verify("P2", 1)
            expect(card).to_contain_text("Каталог — есть")
            expect(card).to_contain_text("риск записи в другой раздел")
            click("S04 · Массив и копия")
            verify("P1", 2)
            expect(card).to_contain_text("Массив деградировал")
            expect(card).to_contain_text("Копия просрочена")
            if screenshot:
                page.locator("#storage").screenshot(path=screenshot)
            click("Нет данных")
            verify("P1", 0, 3)
            expect(card).to_contain_text("остаются открытыми")
        with service(root):
            page.set_viewport_size({"width": 360, "height": 780})
            page.goto(url)
            click("Риски тома")
            verify("P1", 0, 3)
            click("Массив восстановлен")
            verify("P2", 1)
            expect(card.locator(".risk")).to_contain_text("Копия просрочена")
            click("Все три в норме")
            verify("clear", 0)
            click("Нет данных")
            verify("gap", 0, 3)
            expect(card).to_contain_text("Состояние неизвестно")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            click("Журнал")
            expect(page.locator("#events")).to_contain_text("Массив деградировал")
            expect(page.locator("#events")).to_contain_text("риск записи в другой раздел")
            assert not errors, errors
            print("S03 S04 PASS", browser.version, "1180 / 360")
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
