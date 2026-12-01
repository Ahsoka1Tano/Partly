from dataclasses import dataclass
from os import getenv


@dataclass(frozen=True)
class Rules:
    installments: int = 4
    interval_days: int = 7
    maximum_limit: int = 10_000_000

    def __post_init__(self):
        if self.installments < 2 or self.interval_days < 1 or self.maximum_limit < 1:
            raise ValueError("Invalid BNPL configuration")

    @classmethod
    def from_env(cls):
        return cls(
            int(getenv("PARTLY_INSTALLMENTS", "4")),
            int(getenv("PARTLY_INTERVAL_DAYS", "7")),
            int(getenv("PARTLY_MAX_LIMIT", "10000000")),
        )


@dataclass(frozen=True)
class Profile:
    income: int
    expenses: int
    balance: int
    debt: int = 0
    overdue: bool = False
    paid_late: bool = False


@dataclass(frozen=True)
class Decision:
    approved: bool
    limit: int
    reason: str
    amounts: tuple[int, ...]


REASONS = {
    "approved": "Покупка одобрена, потому что первый взнос доступен, а остаток укладывается в лимит.",
    "overdue": "Оплата частями недоступна, пока у вас есть просроченный платёж.",
    "limit": "Сумма после первого взноса превышает ваш доступный лимит.",
    "balance": "На виртуальном балансе недостаточно средств для первого взноса.",
}


DEFAULT_RULES = Rules()


def available_limit(profile: Profile, rules: Rules = DEFAULT_RULES) -> int:
    if profile.overdue:
        return 0
    free_income = max(0, profile.income - profile.expenses)
    budget = min(rules.maximum_limit, 2 * free_income)
    if profile.paid_late:
        budget = budget * 3 // 4
    return max(0, budget - profile.debt)


def assess(profile: Profile, price: int, rules: Rules = DEFAULT_RULES) -> Decision:
    if price < rules.installments:
        raise ValueError("Price must cover at least one kopeck per installment")
    amount, remainder = divmod(price, rules.installments)
    amounts = tuple(
        amount + int(index < remainder) for index in range(rules.installments)
    )
    limit = available_limit(profile, rules)
    reason = "approved"
    if profile.overdue:
        reason = "overdue"
    elif price - amounts[0] > limit:
        reason = "limit"
    elif amounts[0] > profile.balance:
        reason = "balance"
    return Decision(reason == "approved", limit, reason, amounts)
