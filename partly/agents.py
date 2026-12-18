"""Two LangGraph agents: the underwriter explains a decision, the reminder
writes a payment notice.

Deterministic code decides and computes every amount. GigaChat may only
rephrase the first sentence. Code supplies the next step unchanged. A
rephrasing is accepted only if it passes `check_sentence`: one sentence, the
same numbers, no new numbers and no jargon. Otherwise the factual template is
shown and the interface marks it as the template mode.
"""

import logging
import re
from dataclasses import asdict
from datetime import date
from os import getenv
from typing import TypedDict

from gigachat import GigaChat
from gigachat.exceptions import GigaChatException
from httpx import HTTPError
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from .risk import Decision, Forecast, Profile, assess, valid_money

logger = logging.getLogger(__name__)

MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
JARGON = (
    "скоринг", "андеррайт", "bnpl", "дефолт", "аннуитет", "амортиз",
    "кредитн", "рейтинг", "dti", "пдн", "нейросет", "модель",
    "q75", "q 75", "квантил", "перцентил", "резерв",
)
GIGACHAT_URL = "https://gigachat.devices.sberbank.ru/api/v1"
NUMBER = re.compile(r"\d(?:[\d\s  ]*\d)?(?:,\d+)?")
DATE = re.compile(r"\b\d{1,2}\s+(?:" + "|".join(MONTHS) + r")\b", re.IGNORECASE)
DECISION_SYSTEM = (
    "Вы помощник Partly. Перефразируйте только причину решения одним простым "
    "предложением на «вы». Деньги в кошельке доступны сейчас. После первого взноса "
    "остается заплатить за покупку, и с лимитом сравнивают именно эту сумму. "
    "Сохраните смысл, порядок сумм, ₽, даты и указание на прогноз. "
    "Без расчётов, терминов, новых причин, советов или обещаний. Верните только текст."
)
REMINDER_SYSTEM = (
    "Перепишите напоминание Partly одним простым предложением на «вы». "
    "Сохраните товар, дату, суммы по порядку, ₽ и действие клиента. "
    "Не путайте будущее списание с просрочкой. Не добавляйте советов или обещаний."
)
EXAMPLES = {
    "approved": (
        "В кошельке 5 000 ₽, этого хватает на первый взнос 1 500 ₽.",
        "У вас в кошельке 5 000 ₽, этого достаточно на первый взнос 1 500 ₽.",
    ),
    "limit": (
        "После первого взноса за покупку нужно заплатить ещё 30 000 ₽, это больше доступного лимита 25 000 ₽.",
        "После первого взноса за покупку нужно доплатить 30 000 ₽, а это больше вашего лимита 25 000 ₽.",
    ),
    "balance": (
        "Для первого взноса нужно 2 000 ₽, а в кошельке сейчас 800 ₽.",
        "На первый взнос нужно 2 000 ₽, а в вашем кошельке только 800 ₽.",
    ),
    "overdue": (
        "Лимит 0 ₽ из-за просроченного платежа на 1 500 ₽ со сроком оплаты 12 декабря.",
        "Ваш лимит равен 0 ₽ из-за просроченного платежа на 1 500 ₽, который нужно было внести 12 декабря.",
    ),
    "insufficient_data": (
        "Данных для расчёта лимита недостаточно, поскольку не подтверждены платежи по долгам.",
        "Для расчёта вашего лимита недостаточно данных, потому что платежи по долгам ещё не подтверждены.",
    ),
    "budget_deficit": (
        "По прогнозу, к 18 декабря на обязательные расходы не хватит 750 ₽.",
        "По прогнозу, к 18 декабря вам не хватит 750 ₽ на обязательные расходы.",
    ),
    "schedule": (
        "По прогнозу, к 7 января на взносы нужно 8 000,01 ₽, доступно 8 000 ₽, не хватит 0,01 ₽.",
        "По прогнозу, к 7 января на взносы потребуется 8 000,01 ₽, а доступно будет 8 000 ₽, поэтому не хватит 0,01 ₽.",
    ),
    "upcoming": (
        "20 января спишем 1 250 ₽ за Click M2, оставьте эту сумму на балансе.",
        "20 января спишем 1 250 ₽ за Click M2, пожалуйста, оставьте эту сумму на балансе.",
    ),
    "low_balance": (
        "20 января спишем 1 250 ₽ за Click M2, а на балансе сейчас 300 ₽, пополните кошелёк заранее.",
        "20 января спишем 1 250 ₽ за Click M2, а на балансе пока 300 ₽, поэтому пополните кошелёк заранее.",
    ),
    "overdue_notice": (
        "Платёж 1 250 ₽ за Click M2 просрочен с 20 января, погасите его в разделе «Платежи».",
        "Платёж 1 250 ₽ за Click M2 просрочен с 20 января, пожалуйста, погасите его в разделе «Платежи».",
    ),
}
REMINDERS = {"upcoming", "low_balance", "overdue_notice"}
KEEP = {
    "approved": (r"кошельке.*₽.*(?:хватает|достаточно).*перв\w+ взнос.*₽",),
    "limit": (r"после перв\w+ (?:взнос|платеж).*покупк.*платить.*₽.*(?:больше|превышает).*лимит.*₽",),
    "balance": (r"перв\w+ (?:взнос|плат[её]ж).*₽.*кошельке.*₽",),
    "overdue": (r"лимит.*0\s*₽", r"просроч"),
    "insufficient_data": (r"нет|недостат", r"данн|сведен", r"лимит"),
    "budget_deficit": (r"не хват", r"обязательн|долг|запас"),
    "schedule": (r"взнос.*₽.*доступно.*₽.*не хват.*₽",),
    "upcoming": (r"спишем|снимем", r"баланс", r"оставьте|убедитесь|проверьте|проследите|держите"),
    "low_balance": (r"спишем|снимем", r"баланс", r"пополните"),
    "overdue_notice": (r"просроч", r"погасите", r"«Платежи»"),
}


NBSP = " "


def rub(kopecks: int) -> str:
    """Amount in rubles; non-breaking spaces keep a sum on one line."""
    rubles, rest = divmod(kopecks, 100)
    whole = f"{rubles:,}".replace(",", NBSP)
    return f"{whole},{rest:02d}{NBSP}₽" if rest else f"{whole}{NBSP}₽"


def human_day(value: date) -> str:
    return f"{value.day} {MONTHS[value.month - 1]}"


def numbers(text: str) -> list[str]:
    found = []
    for raw in NUMBER.findall(text):
        value = re.sub(r"[\s  ]", "", raw)
        found.append(value.removesuffix(",00"))
    return found


def check_sentence(
    text: str, reference: str, keep: tuple[str, ...] = (), *, reason: str | None = None
) -> str | None:
    """Return why a sentence is rejected, or None when it can be shown."""
    text = text.strip()
    if not 15 <= len(text) <= 260 or "\n" in text:
        return "length"
    if re.search(r"[.!?…]", text[:-1]) or text[-1] not in ".!":
        return "not_one_sentence"
    lowered = " ".join(text.casefold().split())
    if any(word in lowered for word in JARGON):
        return "jargon"
    actual, expected = numbers(text), numbers(reference)
    if sorted(actual) != sorted(expected):
        return "numbers"
    if text.count("₽") != reference.count("₽"):
        return "currency"
    if not all(re.search(stem, text, re.IGNORECASE) for stem in keep):
        return "meaning"
    original = " ".join(reference.casefold().split())
    if actual != expected or DATE.findall(lowered) != DATE.findall(original):
        return "meaning"
    if reason is None:
        return None
    # Do not let a rewrite introduce another cause or change a required action.
    for stem in (
        "прогноз", "запас", "расход", "долг", "не подтвержд", "ежемесячн",
        "просроч", "лимит", "кошел", "баланс", "пополн", "зарплат", "доход",
    ):
        if (stem in original) != (stem in lowered):
            return "meaning"
    if re.search(r"гарант|одобр|отказ|не (?:больше|превыш|погас|пополн|спиш|сним|просроч)|уже спис", lowered):
        return "meaning"
    if reason in REMINDERS:
        if reason == "overdue_notice" and "спиш" in lowered:
            return "meaning"
    elif re.search(r"спис|спиш|оформ|получите|выберите|погасите|внесите|на сч[её]т", lowered):
        return "meaning"
    if reason == "approved" and re.search(r"не хват|недостат|не достат", lowered):
        return "meaning"
    if reason == "limit" and re.search(r"останется|осталось|меньше|ниже|не нужно|не надо", lowered):
        return "meaning"
    if reason == "balance" and re.search(r"(?<!не )\b(?:хватает|хватит|достаточно)\b", lowered):
        return "meaning"
    if reason == "overdue" and "первый" in original and "перв" not in lowered:
        return "meaning"
    return None


def missing_data_sentence(profile: Profile) -> str:
    if profile.calendar_known_on and profile.calendar_known_on > profile.as_of:
        return "Для расчёта лимита недостаточно данных о вашем финансовом календаре."
    if not valid_money(profile.monthly_expenses) or not profile.monthly_expenses:
        return "Для расчёта лимита недостаточно данных о ваших ежемесячных расходах."
    if not profile.obligations_complete:
        return "Для расчёта лимита недостаточно данных об обязательных платежах."
    pending = {
        event.kind for event in profile.events
        if event.known_on <= profile.as_of and not event.confirmed
    }
    items = []
    if "expense" in pending:
        items.append("расходы")
    if "debt" in pending:
        items.append("платежи по долгам")
    if items:
        return f"Данных для расчёта лимита недостаточно, поскольку не подтверждены {' и '.join(items)}."
    return "Недостаточно данных о средствах и обязательных платежах для расчёта лимита."


def deficit_sentence(projection: Forecast) -> str:
    day = next(day for day in projection.days if day.cash < 0)
    when = human_day(date.fromisoformat(day.day))
    costs = []
    if day.expenses or projection.reserved_expenses:
        costs.append("обязательные расходы")
    if day.debts:
        costs.append("платежи по долгам")
    shortage = f"По прогнозу, к {when} не хватит {rub(-day.cash)}"
    if not costs:
        return f"{shortage}, чтобы сохранить запас на непредвиденные траты."
    extra = " с учётом запаса на непредвиденные траты" if day.reserve else ""
    return f"{shortage} на {' и '.join(costs)}{extra}."


def income_note(profile: Profile, projection: Forecast) -> str:
    """Explain exclusions only for relevant plans known at the time of the quote."""
    pending = [
        event for event in profile.events
        if event.kind in ("income", "additional") and event.amount > 0
        and event.known_on <= profile.as_of < event.day
        and event.day.isoformat() <= projection.days[-1].day
        and (event.settled_on is None or event.settled_on > profile.as_of)
    ]
    if not pending:
        return ""
    if projection.history_mode == "group":
        example = ", включая зарплату," if any(e.kind == "income" for e in pending) else ""
        return f" Без полной истории операций доходы{example} учтём только после зачисления."
    if any(not event.confirmed for event in pending):
        return " Неподтверждённые доходы не учитываем, пока они только в планах."
    return ""


def decision_parts(
    profile: Profile,
    price: int,
    decision: Decision,
    past_due: tuple[tuple[date, int], ...] = (),
) -> tuple[str, str]:
    """Return a single rephraseable cause and separate, fixed guidance."""
    first = decision.amounts[0]
    rest = price - first
    if decision.reason == "overdue":
        if not past_due:
            return (
                "Лимит 0 ₽, пока есть просроченный платёж.",
                "Погасите просрочку в разделе «Платежи»."
            )
        amount = sum(value for _, value in past_due)
        earliest = human_day(min(due for due, _ in past_due))
        if len(past_due) == 1:
            cause = f"Лимит 0 ₽ из-за просроченного платежа на {rub(amount)} со сроком оплаты {earliest}."
        else:
            cause = (
                f"Лимит 0 ₽ из-за просроченных платежей (всего {len(past_due)}) "
                f"на общую сумму {rub(amount)}, первый из них нужно было внести {earliest}."
            )
        action = "Погасите просрочку в разделе «Платежи»."
        if amount > profile.balance:
            action = f"Пополните кошелёк на {rub(amount - profile.balance)} и погасите просрочку в разделе «Платежи»."
        return cause, action
    if decision.reason == "insufficient_data":
        return missing_data_sentence(profile), "Проверьте и уточните данные в разделе «Partly Финансы»."
    if decision.reason == "balance":
        return (
            f"Для первого взноса нужно {rub(first)}, а в кошельке сейчас {rub(profile.balance)}.",
            f"Пополните кошелёк на {rub(first - profile.balance)} и повторите проверку."
        )
    if decision.approved:
        return (
            f"В кошельке {rub(profile.balance)}, этого хватает на первый взнос {rub(first)}.",
            f"Следующие три платежа в сумме составят {rub(rest)} и укладываются в лимит {rub(decision.limit)}. "
            "Первый взнос спишем, когда вы подтвердите покупку."
        )

    note = income_note(profile, decision.forecast)
    if decision.reason == "budget_deficit":
        return (
            deficit_sentence(decision.forecast),
            f"{note} Проверьте платежи в календаре и отложите покупку до пополнения кошелька.".strip(),
        )
    if decision.reason == "limit":
        action = (
            "Уменьшите сумму заказа и повторите проверку."
            if decision.limit else "Дождитесь пополнения кошелька и повторите проверку."
        )
        return (
            f"После первого взноса за покупку нужно заплатить ещё {rub(rest)}, "
            f"это больше доступного лимита {rub(decision.limit)}.",
            f"В кошельке сейчас {rub(profile.balance)}.{note} {action}",
        )
    # Cash can fall below the cumulative payments even between two due dates.
    for day in decision.forecast.days:
        needed = sum(
            amount for due, amount in zip(decision.dates, decision.amounts, strict=True)
            if due <= day.day
        )
        if needed > day.cash:
            when = human_day(date.fromisoformat(day.day))
            return (
                f"По прогнозу, к {when} на взносы по этой покупке нужно {rub(needed)}, "
                f"доступно {rub(day.cash)}, не хватит {rub(needed - day.cash)}.",
                f"{note} Выберите покупку дешевле или перенесите её на более позднюю дату.".strip(),
            )
    return "По этому графику не хватит денег на взносы.", "Выберите покупку дешевле."


def decision_sentence(
    profile: Profile, price: int, decision: Decision,
    past_due: tuple[tuple[date, int], ...] = (),
) -> str:
    """The same explanation for checkout, without calling the language model."""
    return " ".join(decision_parts(profile, price, decision, past_due))


def limit_sentence(projection: Forecast) -> str:
    if projection.reason == "overdue":
        return "Лимит 0 ₽, пока есть просроченный платёж."
    if projection.reason == "insufficient_data":
        return "Недостаточно данных о средствах и обязательных платежах для расчёта лимита."
    if projection.reason == "budget_deficit":
        return "Лимит 0 ₽, потому что по прогнозу денег не хватит даже без новой покупки."
    day = next(day for day in projection.days if day.day == projection.limiting_date)
    factors = ["деньги в кошельке"]
    if day.savings:
        factors.append("накопления")
    if day.income or day.additional:
        factors.append("поступления")
    if day.expenses or projection.reserved_expenses:
        factors.append("обязательные расходы")
    if day.debts:
        factors.append("платежи по долгам")
    if day.reserve:
        factors.append("запас на непредвиденные траты")
    items = factors[0] if len(factors) == 1 else f"{', '.join(factors[:-1])} и {factors[-1]}"
    return (
        f"Лимит {rub(projection.limit)} — максимальная сумма платежей после первого взноса. "
        f"В прогнозе на 21 день учли {items}."
    )


def reminder_sentence(kind: str, amount: int, due: date, product: str, balance: int) -> str:
    if kind == "overdue":
        top_up = "пополните кошелёк и " if balance < amount else ""
        return (
            f"Платёж {rub(amount)} за {product} просрочен с {human_day(due)}, "
            f"{top_up}погасите его в разделе «Платежи»."
        )
    if kind == "low_balance":
        return (
            f"{human_day(due)} спишем {rub(amount)} за {product}, а на балансе "
            f"сейчас {rub(balance)}, пополните кошелёк заранее."
        )
    return (
        f"{human_day(due)} спишем {rub(amount)} за {product}, оставьте эту "
        "сумму на балансе."
    )


def rephrase(reference: str, reason: str, *, product: str | None = None) -> dict:
    """Ask GigaChat to rephrase a factual sentence; keep it only if it passes."""
    credentials = getenv("GIGACHAT_CREDENTIALS")
    if not credentials:
        return {"text": reference, "mode": "template", "fallback": "disabled"}
    example, reply = EXAMPLES[reason]
    system = REMINDER_SYSTEM if reason in REMINDERS else DECISION_SYSTEM
    try:
        with GigaChat(
            credentials=credentials,
            scope=getenv("GIGACHAT_SCOPE") or "GIGACHAT_API_PERS",
            model=getenv("GIGACHAT_MODEL") or "GigaChat",
            # The SDK default host is unreachable from some networks; this one is stable.
            base_url=getenv("GIGACHAT_BASE_URL") or GIGACHAT_URL,
            ca_bundle_file=getenv("GIGACHAT_CA_BUNDLE_FILE") or None,
            timeout=float(getenv("GIGACHAT_TIMEOUT") or 12),
        ) as chat:
            response = chat.chat(
                {
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": example},
                        {"role": "assistant", "content": reply},
                        {"role": "user", "content": reference},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 80,
                }
            )
        answer = (
            (response.choices[0].message.content or "").strip().strip("«»\"' ")
            if response.choices
            else ""
        )
    except (GigaChatException, HTTPError, OSError, ValidationError, ValueError) as error:
        logger.warning("GigaChat fallback (%s)", type(error).__name__)
        return {"text": reference, "mode": "template", "fallback": "error"}
    problem = check_sentence(answer, reference, KEEP[reason], reason=reason)
    if not problem and product and product not in answer:
        problem = "meaning"
    if problem:
        logger.info("GigaChat answer rejected: %s", problem)
        return {"text": reference, "mode": "template", "fallback": problem}
    return {"text": answer, "mode": "gigachat", "fallback": None}


class AgentState(TypedDict, total=False):
    profile: Profile
    past_due: tuple[tuple[date, int], ...]
    price: int
    decision: dict
    reference: str
    cause: str
    guidance: str
    keep: tuple[str, ...]
    limit_text: str
    kind: str
    overdue: bool
    amount: int
    balance: int
    due: date
    product: str
    reason: str
    text: str
    mode: str
    fallback: str | None


def evaluate(state: AgentState):
    decision = assess(state["profile"], state["price"])
    cause, guidance = decision_parts(
        state["profile"], state["price"], decision, state.get("past_due", ())
    )
    return {
        "decision": asdict(decision),
        "reason": decision.reason,
        "cause": cause,
        "guidance": guidance,
        "reference": f"{cause} {guidance}",
        "keep": KEEP[decision.reason],
        "limit_text": limit_sentence(decision.forecast),
    }


def explain(state: AgentState):
    result = rephrase(state["cause"], state["reason"])
    result["text"] += " " + state["guidance"]
    return result


def classify_reminder(state: AgentState):
    reason = "upcoming"
    if state["overdue"]:
        reason = "overdue"
    elif state["balance"] < state["amount"]:
        reason = "low_balance"
    reference = reminder_sentence(
        reason, state["amount"], state["due"], state["product"], state["balance"]
    )
    keep = KEEP["overdue_notice" if reason == "overdue" else reason]
    return {"reason": reason, "reference": reference, "keep": keep}


def phrase_reminder(state: AgentState):
    key = "overdue_notice" if state["overdue"] else state["reason"]
    return rephrase(state["reference"], key, product=state["product"])


UNDERWRITER = (
    StateGraph(AgentState)
    .add_node("evaluate", evaluate)
    .add_node("explain", explain)
    .add_edge(START, "evaluate")
    .add_edge("evaluate", "explain")
    .add_edge("explain", END)
    .compile()
)
REMINDER = (
    StateGraph(AgentState)
    .add_node("classify", classify_reminder)
    .add_node("phrase", phrase_reminder)
    .add_edge(START, "classify")
    .add_edge("classify", "phrase")
    .add_edge("phrase", END)
    .compile()
)
