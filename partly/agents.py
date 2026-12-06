"""Two LangGraph agents: the underwriter explains a decision, the reminder
writes a payment notice.

Deterministic code decides and computes every amount. The agents receive a
ready sentence built from those facts, and GigaChat may only rephrase it. A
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

from .risk import Decision, Forecast, Profile, assess

logger = logging.getLogger(__name__)

MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
JARGON = (
    "скоринг", "андеррайт", "bnpl", "дефолт", "аннуитет", "амортиз",
    "кредитн", "рейтинг", "dti", "пдн", "нейросет", "модель",
)
GIGACHAT_URL = "https://gigachat.devices.sberbank.ru/api/v1"
NUMBER = re.compile(r"\d(?:[\d\s  ]*\d)?(?:,\d+)?")
SYSTEM = (
    "Ты помогаешь учебному сервису оплаты частями Partly разговаривать с "
    "клиентом. Перепиши текст одним коротким предложением простыми словами, "
    "по-дружески и на «вы». Сохрани смысл и все числа ровно так, как они "
    "написаны, суммы — со знаком ₽. Сохрани, кто что делает: сервис "
    "списывает деньги, а клиента просят пополнить кошелёк или оставить сумму "
    "на балансе. Говори «баланс» и «кошелёк», а не «счёт». Не добавляй других "
    "чисел, советов, извинений и терминов. Ответь только этим предложением."
)
# Worked examples shown to the model before each request (few-shot).
EXAMPLES = (
    (
        "Покупка одобрена: первый платёж 1 500 ₽ есть на балансе, а остаток 4 500 ₽ укладывается в лимит 20 000 ₽.",
        "Покупка одобрена: первый платёж 1 500 ₽ спишем с баланса сразу, а остаток 4 500 ₽ спокойно помещается в ваш лимит 20 000 ₽.",
    ),
    (
        "Остаток после первого платежа 30 000 ₽ больше вашего доступного лимита 25 000 ₽.",
        "После первого платежа останется 30 000 ₽, а это больше вашего лимита 25 000 ₽, поэтому частями эту покупку не оформить.",
    ),
    (
        "Для первого платежа нужно 2 000 ₽, а на балансе сейчас 800 ₽.",
        "Чтобы внести первый платёж 2 000 ₽, пополните баланс: сейчас на нём только 800 ₽.",
    ),
    (
        "Лимит 0 ₽, пока есть просроченный платёж.",
        "Пока есть просроченный платёж, ваш лимит составляет 0 ₽.",
    ),
    (
        "20 января спишем 1 250 ₽ за Click M2, а на балансе сейчас 300 ₽, пополните кошелёк заранее.",
        "20 января спишем 1 250 ₽ за Click M2, а на балансе пока 300 ₽, поэтому пополните кошелёк заранее.",
    ),
)
# Words a rephrasing must keep so that the meaning cannot flip.
KEEP = {
    "approved": (r"одобр", r"перв", r"оста[тнв]", r"лимит"),
    "limit": (r"оста[тнв]", r"перв", r"лимит"),
    "balance": (r"перв", r"баланс"),
    "overdue": (r"просроч", r"лимит"),
    "insufficient_data": (r"нет|недостат", r"данн|сведен"),
    "budget_deficit": (r"не хват", r"обязательн"),
    "schedule": (r"график|взнос", r"не хват"),
    "upcoming": (r"спи[сш]|сним", r"баланс", r"оставьте|убедитесь|проверьте|проследите|держите"),
    "low_balance": (r"спи[сш]", r"пополн"),
    "overdue_notice": (r"просроч", r"пополн", r"«Платежи»"),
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


def check_sentence(text: str, reference: str, keep: tuple[str, ...] = ()) -> str | None:
    """Return why a sentence is rejected, or None when it can be shown."""
    text = text.strip()
    if not 15 <= len(text) <= 260 or "\n" in text:
        return "length"
    if re.search(r"[.!?…]", text[:-1]) or text[-1] not in ".!":
        return "not_one_sentence"
    lowered = text.casefold()
    if any(word in lowered for word in JARGON):
        return "jargon"
    if sorted(numbers(text)) != sorted(numbers(reference)):
        return "numbers"
    if text.count("₽") != reference.count("₽"):
        return "currency"
    if not all(re.search(stem, text, re.IGNORECASE) for stem in keep):
        return "meaning"
    return None


def decision_sentence(profile: Profile, price: int, decision: Decision) -> str:
    first = decision.amounts[0]
    rest = price - first
    if decision.reason == "overdue":
        return "Лимит 0 ₽, пока есть просроченный платёж."
    if decision.reason == "insufficient_data":
        return "Недостаточно данных о средствах и обязательных платежах для расчёта лимита."
    if decision.reason == "budget_deficit":
        return "В ближайшие 21 день средств не хватит на уже известные обязательные платежи."
    if decision.reason == "schedule":
        return "По этому графику средств не хватит на один из взносов к сроку оплаты."
    if decision.reason == "limit":
        return (
            f"Остаток после первого платежа {rub(rest)} больше вашего "
            f"доступного лимита {rub(decision.limit)}."
        )
    if decision.reason == "balance":
        return (
            f"Для первого платежа нужно {rub(first)}, а на балансе сейчас "
            f"{rub(profile.balance)}."
        )
    return (
        f"Покупка одобрена: первый платёж {rub(first)} есть на балансе, а "
        f"остаток {rub(rest)} укладывается в лимит {rub(decision.limit)}."
    )


def limit_sentence(projection: Forecast) -> str:
    if projection.reason == "overdue":
        return "Лимит 0 ₽, пока есть просроченный платёж."
    if projection.reason == "insufficient_data":
        return "Недостаточно данных о средствах и обязательных платежах для расчёта лимита."
    limiting = next(
        day for day in projection.days if day.day == projection.limiting_date
    )
    if projection.reason == "budget_deficit":
        return f"Лимит 0 ₽, поскольку к {human_day(date.fromisoformat(limiting.day))} не хватает средств на известные обязательства и резерв."
    reserve = "личным" if projection.history_mode == "personal" else "групповым"
    return (
        f"Лимит {rub(projection.limit)} учитывает прогноз на 21 день, "
        f"а самый тесный бюджет с {reserve} резервом {rub(limiting.reserve)} "
        f"приходится на {human_day(date.fromisoformat(limiting.day))}."
    )


def reminder_sentence(kind: str, amount: int, due: date, product: str, balance: int) -> str:
    if kind == "overdue":
        return (
            f"Платёж {rub(amount)} за {product} просрочен с {human_day(due)}, "
            "пополните кошелёк и погасите его в разделе «Платежи», чтобы лимит пересчитался."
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


def rephrase(reference: str, keep: tuple[str, ...] = ()) -> dict:
    """Ask GigaChat to rephrase a factual sentence; keep it only if it passes."""
    credentials = getenv("GIGACHAT_CREDENTIALS")
    if not credentials:
        return {"text": reference, "mode": "template", "fallback": "disabled"}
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
                        {"role": "system", "content": SYSTEM},
                        *(
                            {"role": role, "content": text}
                            for pair in EXAMPLES
                            for role, text in zip(("user", "assistant"), pair)
                        ),
                        {"role": "user", "content": reference},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 120,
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
    problem = check_sentence(answer, reference, keep)
    if problem:
        logger.info("GigaChat answer rejected: %s", problem)
        return {"text": reference, "mode": "template", "fallback": problem}
    return {"text": answer, "mode": "gigachat", "fallback": None}


class AgentState(TypedDict, total=False):
    profile: Profile
    price: int
    decision: dict
    reference: str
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
    return {
        "decision": asdict(decision),
        "reason": decision.reason,
        "reference": decision_sentence(state["profile"], state["price"], decision),
        "keep": KEEP[decision.reason],
        "limit_text": limit_sentence(decision.forecast),
    }


def explain(state: AgentState):
    return rephrase(state["reference"], state["keep"])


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
    return rephrase(state["reference"], state["keep"])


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
