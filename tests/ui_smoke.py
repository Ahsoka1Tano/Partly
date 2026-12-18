"""Run against the isolated local demo API and Vite with Python Playwright and Chrome."""
from playwright.sync_api import expect, sync_playwright


def check(page):
    page.goto("http://127.0.0.1:5173/")
    cards = page.locator(".product")
    expect(cards).to_have_count(42)
    for width, columns in [(320, 2), (375, 2), (390, 2), (430, 2), (768, 3),
                           (1024, 4), (1440, 5), (1920, 5)]:
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert cards.evaluate_all(
            "els => els.filter(el => el.offsetTop === els[0].offsetTop).length"
        ) == columns

    page.get_by_role("button", name="Войти", exact=True).click()
    page.get_by_text("Войти в демо-профиль").click()
    page.locator("dialog").wait_for(state="hidden")
    page.get_by_role("searchbox").fill("Sonic Studio")
    page.get_by_role("link", name="Sonic Studio", exact=True).click()
    page.get_by_text("Купить", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("listitem")).to_have_count(4)
    expect(dialog.get_by_text("2 122,50 ₽", exact=True)).to_have_count(4)
    expect(dialog.get_by_text("Сегодня", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Доступный лимит", exact=True)).to_be_visible()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        check(browser.new_page(locale="ru-RU"))
        browser.close()
