"""Run with Python, Playwright and its Chromium browser installed."""

import json
import shutil
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from backend_server import save_round_feedback
from feedback_store import FeedbackStore, RecentAnswers


class Fixture(BaseHTTPRequestHandler):
    recent = RecentAnswers()
    lose_reply = True

    def do_GET(self):
        self.reply("text/html", """<style>button {display:none!important}</style>
            <script>window.keys=0;document.onkeydown=()=>window.keys++</script>""")

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/feedback/round":
            state = save_round_feedback(payload, self.server.store, self.recent)
            if self.lose_reply:
                Fixture.lose_reply = False
                self.send_error(503)
                return
            self.reply("application/json", json.dumps(state))
            return
        sources = [{"number": number, "title": "借阅说明" * number * 5,
                    "url": "https://www.lib.pku.edu.cn/", "page_id": number} for number in (1, 2)]
        result = {"answer_status": "answered", "sources": sources, "request_id": "fixture",
                  "results": sources, "paragraphs": [{"text": "请先查询馆藏。", "citations": [1, 2]}]}
        self.recent.remember(dict(result, query=payload["query"], answer="请先查询馆藏。"))
        events = [{"type": "start"}, {"type": "delta", "text": "请先查询"},
                  {"type": "done", "result": result}]
        self.reply("application/x-ndjson", "".join(
            json.dumps(dict(event, seq=index, request_id="fixture")) + "\n"
            for index, event in enumerate(events, start=1)))

    def reply(self, mime, content):
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.end_headers()
        self.wfile.write(content.encode())


def exercise(page, other, url, store):
    page.goto(url)
    other.goto(url)
    page.locator(".pku-mvp-launcher").click()
    panel = page.locator(".pku-mvp-panel")
    editor = page.locator(".pku-mvp-input")
    editor.fill("借书")
    editor.dispatch_event("keydown", {"key": "Enter", "isComposing": True, "bubbles": True})
    expect(editor).to_have_value("借书")
    editor.press("Shift+Enter")
    assert editor.bounding_box()["height"] > 40
    editor.press("Enter")
    expect(page.locator(".pku-mvp-source")).to_have_count(2)
    assert page.evaluate("window.keys") == 0
    expect(page.locator(".up")).to_have_count(1)
    page.locator(".down").click()
    submit = page.locator(".pku-mvp-feedback [type=submit]")
    expect(submit).to_be_disabled()
    consent = page.locator("[name=analysisConsent]")
    expect(consent).not_to_be_checked()
    consent.check()
    expect(submit).to_be_disabled()
    page.get_by_text("其他", exact=True).click()
    expect(submit).to_be_disabled()
    page.get_by_text("取消", exact=True).click()
    assert not store.active()
    page.locator(".down").click()
    page.get_by_text("其他", exact=True).click()
    page.locator(".pku-mvp-close").click()
    page.locator(".pku-mvp-launcher").click()
    expect(submit).to_be_hidden()
    page.locator(".down").click()
    expect(consent).not_to_be_checked()
    consent.check()
    page.get_by_text("回答不准确", exact=True).click()
    detail = page.locator(".pku-mvp-feedback textarea")
    detail.fill("时间表有变化")
    submit.click()
    expect(page.locator(".retry-vote")).to_be_visible()
    expect(detail).to_have_value("时间表有变化")
    page.locator(".retry-vote").click()
    expect(page.locator(".down")).to_have_attribute("aria-pressed", "true")
    assert len(store.active()) == 1
    assert store.active()[0]["source_ids"] == [1, 2]
    assert store.active()[0]["deepseek_consent"] is True
    assert store.active()[0]["reasons"] == ["回答不准确"]
    expect(page.locator(".up")).to_be_disabled()
    expect(submit).to_be_hidden()
    page.locator(".pku-mvp-close").click()
    page.locator(".pku-mvp-launcher").click()
    expect(page.locator(".down")).to_have_attribute("aria-pressed", "true")
    page.locator(".down").click()
    expect(page.locator(".up")).to_be_enabled()
    assert not store.active()
    page.locator(".up").click()
    expect(page.locator(".up")).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".down")).to_be_disabled()
    assert len(store.active()) == 1 and not store.active(negative_only=True)
    page.locator(".up").click()
    expect(page.locator(".down")).to_be_enabled()
    assert not store.active()
    print("input, host isolation, sources, retry, undo and re-vote passed")
    handle = page.locator(".pku-mvp-resize")
    handle.hover()
    page.mouse.down()
    box = handle.bounding_box()
    page.mouse.move(box["x"] - 55, box["y"] - 55)
    page.mouse.up()
    assert panel.bounding_box()["width"] > 440 and editor.bounding_box()["height"] > 80
    page.set_viewport_size({"width": 320, "height": 410})
    assert panel.bounding_box()["width"] < 320
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
    page.locator(".pku-mvp-new").click()
    expect(page.locator(".pku-mvp-feedback")).to_have_count(0)
    page.locator(".pku-mvp-theme").click()
    picker = page.locator("#wallpaper [type=file]")
    for color in ("black", "white"):
        page.evaluate("color => document.body.style.background = color", color)
        image = page.screenshot(clip={"x": 0, "y": 0, "width": 8, "height": 4})
        picker.set_input_files({"name": color+".png", "mimeType": "image/png", "buffer": image})
        other.locator(".pku-mvp-launcher.has-image").wait_for()
        book = other.locator(".pku-mvp-launcher svg")
        expect(book).to_be_visible()
        expect(book).to_have_css("stroke", "rgb(255, 255, 255)")
        expect(book).to_have_css("fill", "none")
        background = other.locator(".pku-mvp-launcher").evaluate("el => getComputedStyle(el).backgroundImage")
        assert "data:image/" in background
        expect(panel).to_have_css("--wallpaper", background)
        if color == "black":
            blur = page.locator("[name=wallpaperBlur]")
            mask = page.locator("[name=wallpaperMask]")
            blur.press("ArrowRight")
            mask.press("ArrowLeft")
            expect(other.locator(".pku-mvp-panel")).to_have_css("--mask", "59%")
            page.locator("#wallpaper .reset").click()
            expect(blur).to_have_value("8")
            expect(mask).to_have_value("60")
            expect(blur).to_be_enabled()
            expect(mask).to_be_enabled()
            expect(other.locator(".pku-mvp-launcher")).to_have_css("background-image", background)
            blur.press("ArrowLeft")
            mask.press("ArrowRight")
            expect(other.locator(".pku-mvp-panel")).to_have_css("--blur", "7px")
            expect(other.locator(".pku-mvp-panel")).to_have_css("--mask", "61%")
            page.locator("#wallpaper .remove").click()
            expect(other.locator(".pku-mvp-launcher.has-image")).to_have_count(0)
            expect(book).to_be_visible()
    page.locator("[name=wallpaperBlur]").press("ArrowRight")
    other.locator(".pku-mvp-launcher").click()
    expect(other.locator(".pku-mvp-panel")).to_have_css("--blur", "9px")
    other.reload()
    other.locator(".pku-mvp-launcher.has-image").wait_for()
    print("drag, narrow window, upload, sync, reset and reload passed")


def main():
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as engine, ThreadingHTTPServer(
        ("127.0.0.1", 0), Fixture
    ) as server:
        server.store = FeedbackStore(Path(tmp) / "feedback.sqlite3")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        extension = Path(tmp) / "extension"
        shutil.copytree(Path(__file__).parent / "extension", extension)
        for filename, original, replacement in [
            ("manifest.json", "https://www.lib.pku.edu.cn/*", "http://127.0.0.1/*"),
            ("content.js", 'mode: "closed"', 'mode: "open"'),
            ("background.js", "http://127.0.0.1:18765", url),
        ]:
            path = extension / filename
            path.write_text(path.read_text(encoding="utf-8").replace(original, replacement), encoding="utf-8")
        for restart in (False, True):
            context = engine.chromium.launch_persistent_context(
                str(Path(tmp) / "profile"), channel="chromium", headless=True,
                args=[f"--disable-extensions-except={extension}", f"--load-extension={extension}"])
            try:
                context.set_default_timeout(5000)
                page = context.pages[0]
                page.on("pageerror", lambda error: print(error))
                if restart:
                    page.goto(url)
                    page.locator(".pku-mvp-launcher.has-image").click()
                    expect(page.locator(".pku-mvp-panel")).to_have_css("--blur", "9px")
                    print("restart passed")
                else:
                    exercise(page, context.new_page(), url, server.store)
            finally:
                context.close()
        server.shutdown()


if __name__ == "__main__":
    main()
