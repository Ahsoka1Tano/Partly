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
    page.get_by_role("link", name="Partly Финансы", exact=True).click()
    page.get_by_role("slider", name="Дата прогноза").press("Home")
    expect(page.locator(".forecast strong")).to_have_text("25 000 ₽")
    page.get_by_role("button", name="Все планы", exact=True).click()
    expect(page.locator(".budget-grid")).to_be_visible()
    page.get_by_role("button", name="Следующий месяц").click()
    page.get_by_role("button", name="Сегодня", exact=True).click()
    expect(page.locator('.budget-grid [aria-current="date"]')).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="Добавить расход").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Название").fill("Интернет")
    dialog.get_by_label("Сумма, ₽").fill("345.67")
    dialog.get_by_text("Сохранить расход").click()
    page.get_by_role("button", name="Изменить: Интернет").click()
    dialog.get_by_text("Фактический", exact=True).click()
    dialog.get_by_text("Списать с баланса").click()
    expect(dialog).not_to_be_visible()
    page.get_by_role("button", name="Операции", exact=True).click()
    expense = page.locator(".ledger-row").filter(has_text="Интернет")
    expect(expense.locator("strong")).to_have_text("-345,67 ₽")
    expect(expense.locator("time")).to_be_visible()
    page.get_by_role("searchbox").fill("Forma One")
    page.get_by_role("link", name="Forma One", exact=True).click()
    page.get_by_text("Купить", exact=True).click()
    dialog.get_by_text("Проверить оплату частями").click()
    expect(dialog.locator(".receipt dd").first).to_have_text("39 990 ₽")
    expect(dialog.locator(".receipt dd").nth(1)).to_have_text("9 997,50 ₽")
    expect(dialog.locator(".receipt dd").nth(2)).to_have_text("29 992,50 ₽")
    expect(dialog.locator(".calculation .ribbon")).not_to_be_visible()
    dialog.get_by_text("Подробнее о расчёте").click()
    expect(dialog.locator(".calculation .ribbon")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    page.get_by_role("searchbox").fill("Sonic Studio")
    page.get_by_role("link", name="Sonic Studio", exact=True).click()
    page.get_by_text("Купить", exact=True).click()
    expect(dialog.get_by_role("listitem")).to_have_count(4)
    expect(dialog.get_by_text("2 122,50 ₽", exact=True)).to_have_count(4)
    expect(dialog.get_by_text("Сегодня", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Доступный лимит", exact=True)).to_be_visible()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        check(browser.new_page(locale="ru-RU"))
        browser.close()
