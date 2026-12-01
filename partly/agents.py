import logging
from dataclasses import asdict
from os import getenv
from typing import TypedDict

from gigachat import GigaChat
from gigachat.exceptions import GigaChatException
from httpx import HTTPError
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from .risk import REASONS, Profile, Rules, assess

logger = logging.getLogger(__name__)

ALTERNATIVES = {
    "approved": "Первый взнос доступен, поэтому вы можете оформить покупку в пределах рассчитанного лимита.",
    "overdue": "Чтобы снова оплачивать покупки частями, погасите просроченный платёж.",
    "limit": "Для оплаты частями не хватает доступного лимита на остаток после первого взноса.",
    "balance": "Пополните виртуальный кошелёк, чтобы внести первый платёж.",
}
REMINDERS = {
    "overdue": (
        "Платёж просрочен, пополните виртуальный кошелёк и погасите взнос в разделе «Платежи».",
        "Откройте раздел «Платежи» и погасите просроченный взнос после пополнения кошелька.",
    ),
    "low_balance": (
        "Скоро платёж, пополните виртуальный кошелёк заранее для автоматического списания.",
        "Проверьте баланс и пополните виртуальный кошелёк к дате ближайшего платежа.",
    ),
    "upcoming": (
        "Скоро платёж, оставьте нужную сумму в виртуальном кошельке до даты списания.",
        "Сохраните сумму ближайшего платежа на виртуальном балансе до даты списания.",
    ),
}


class AgentState(TypedDict, total=False):
    profile: Profile
    price: int
    rules: Rules
    overdue: bool
    amount: int
    balance: int
    decision: dict
    reason: str
    text: str
    mode: str


def choose(phrases: tuple[str, str], reason: str) -> dict:
    credentials = getenv("GIGACHAT_CREDENTIALS")
    if credentials:
        try:
            with GigaChat(
                credentials=credentials,
                scope=getenv("GIGACHAT_SCOPE") or "GIGACHAT_API_PERS",
                ca_bundle_file=getenv("GIGACHAT_CA_BUNDLE_FILE") or None,
                timeout=4,
            ) as chat:
                prompt = (
                    "Выбери более ясное для клиента предложение. "
                    f"Тип решения: {reason}. Ответь только цифрой 1 или 2. "
                    f"1: {phrases[0]} 2: {phrases[1]}"
                )
                response = chat.chat(prompt)
                choice = (
                    (response.choices[0].message.content or "").strip()
                    if response.choices
                    else ""
                )
            if choice in ("1", "2"):
                return {"text": phrases[int(choice) - 1], "mode": "gigachat"}
        except (
            GigaChatException,
            HTTPError,
            OSError,
            ValidationError,
            ValueError,
        ) as error:
            logger.warning("GigaChat fallback (%s)", type(error).__name__)
    return {"text": phrases[0], "mode": "template"}


def evaluate(state: AgentState):
    decision = assess(state["profile"], state["price"], state["rules"])
    return {"decision": asdict(decision), "reason": decision.reason}


def explain(state: AgentState):
    reason = state["reason"]
    return choose((REASONS[reason], ALTERNATIVES[reason]), reason)


def classify_reminder(state: AgentState):
    reason = "upcoming"
    if state["overdue"]:
        reason = "overdue"
    elif state["balance"] < state["amount"]:
        reason = "low_balance"
    return {"reason": reason}


def phrase_reminder(state: AgentState):
    return choose(REMINDERS[state["reason"]], state["reason"])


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
