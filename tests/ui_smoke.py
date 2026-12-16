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
    page.get_by_role("button", name="Каталог", exact=True).click()
    categories = page.get_by_role("dialog")
    expect(categories.get_by_role("button", name="Наушники · 4")).to_be_visible()
    page.keyboard.press("Escape")
    expect(categories).not_to_be_visible()
    page.get_by_role("link", name="Partly Финансы", exact=True).click()
    expect(page.locator(".wallet strong")).to_have_text("25 000 ₽")
    page.get_by_role("button", name="Календарь", exact=True).click()
    dates = page.locator(".budget-grid button")
    expect(dates).to_have_count(22)
    dates.nth(7).click()
    expect(dates.nth(7)).to_have_attribute("aria-pressed", "true")
    page.get_by_role("searchbox").fill("Sonic Studio")
    page.get_by_role("link", name="Sonic Studio", exact=True).click()
    page.get_by_text("Купить", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("listitem")).to_have_count(4)
    expect(dialog.get_by_text("2 122,50 ₽", exact=True)).to_have_count(4)
    expect(dialog.get_by_text("Сегодня", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Доступный лимит", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Проверить оплату частями").click()
    dialog.get_by_role("button", name="Оформить частями").click()
    expect(page.locator(".plan")).to_be_visible()
    page.set_viewport_size({"width": 375, "height": 812})
    page.get_by_role("link", name="Partly Финансы", exact=True).click()
    page.get_by_role("button", name="Обзор", exact=True).click()
    schedule = page.locator(".nearest .ribbon")
    expect(schedule.locator(".part-paid")).to_have_count(1)
    expect(schedule.locator(".part-upcoming")).to_have_count(3)
    expect(schedule.get_by_text("2 122,50 ₽", exact=True)).to_have_count(4)


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        check(browser.new_page(locale="ru-RU"))
        browser.close()
