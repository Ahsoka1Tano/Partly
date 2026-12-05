from dataclasses import dataclass
from os import getenv

MAXIMUM_LIMIT = 10_000_000


@dataclass(frozen=True)
class Rules:
    installments: int = 4
    interval_days: int = 7

    def __post_init__(self):
        if self.installments < 2 or self.interval_days < 1:
            raise ValueError("Invalid BNPL configuration")

    @classmethod
    def from_env(cls):
        return cls(
            int(getenv("PARTLY_INSTALLMENTS", "4")),
            int(getenv("PARTLY_INTERVAL_DAYS", "7")),
        )


@dataclass(frozen=True)
class Profile:
    income: int
    expenses: int
    balance: int
    debt: int = 0
    overdue: bool = False
    paid_late_count: int = 0

    @property
    def discipline_percent(self) -> int:
        return max(0, 100 - 35 * self.paid_late_count)


@dataclass(frozen=True)
class Decision:
    approved: bool
    limit: int
    reason: str
    amounts: tuple[int, ...]


DEFAULT_RULES = Rules()


def available_limit(profile: Profile) -> int:
    if profile.overdue:
        return 0
    twice_base = profile.income - profile.expenses - 2 * profile.debt
    # Keep half-kopecks until the final rounding after the discipline adjustment.
    limit = twice_base * profile.discipline_percent // 200
    return min(MAXIMUM_LIMIT, max(0, limit))


def assess(profile: Profile, price: int, rules: Rules = DEFAULT_RULES) -> Decision:
    if price < rules.installments:
        raise ValueError("Price must cover at least one kopeck per installment")
    amount, remainder = divmod(price, rules.installments)
    amounts = tuple(
        amount + int(index < remainder) for index in range(rules.installments)
    )
    limit = available_limit(profile)
    reason = "approved"
    if profile.overdue:
        reason = "overdue"
    elif price - amounts[0] > limit:
        reason = "limit"
    elif amounts[0] > profile.balance:
        reason = "balance"
    return Decision(reason == "approved", limit, reason, amounts)
