"""Exercise a real retry and status filtering against a disposable database."""
import json
import shutil

from playwright.sync_api import expect, sync_playwright

from tests.server import serve


def main():
    with serve() as url, sync_playwright() as engine:
        browser = engine.chromium.launch(executable_path=shutil.which("google-chrome"))
        page = browser.new_page(viewport={"width": 1200, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        expect(page.locator("#live")).to_have_text("Connected")
        page.click("#new")
        page.select_option("#fail", "1")
        page.click("#send")
        expect(page.locator("#heading")).to_have_text("Job #1 · Completed", timeout=12000)
        details = page.locator("#details")
        expect(details).to_contain_text("Simulated timeout. Retrying in 2s")
        expect(details).to_contain_text("Attempt 2 started")
        result = json.loads(details.locator("pre").inner_text())
        assert result["duplicate_rows"] == 1 and result["blank_cells"]["orders"] == 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        page.set_viewport_size({"width": 390, "height": 844})
        page.click("#new")
        page.select_option("#kind", "text")
        page.select_option("#fail", "0")
        page.click("#send")
        expect(page.locator("#heading")).to_have_text("Job #2 · Completed")
        expect(details.locator("pre")).to_contain_text('"reliable": 2')
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.select_option("#filter", "dead")
        expect(page.locator("#jobs")).to_contain_text("No matching jobs")
        page.select_option("#filter", "done")
        expect(page.locator(".job")).to_have_count(2)
        assert not errors, errors
        browser.close()
        print("CSV retry, text analysis, layout and filtering passed.")


if __name__ == "__main__":
    main()
