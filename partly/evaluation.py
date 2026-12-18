import csv
from datetime import date, timedelta
from pathlib import Path

from .agents import KEEP, check_sentence, decision_parts, limit_sentence
from .risk import CashEvent, Profile, assess


def reference_cases():
    with (
        Path(__file__)
        .with_name("reference_cases.csv")
        .open(newline="", encoding="utf-8") as file
    ):
        for row in csv.DictReader(file):
            day = date(2026, 12, 1)
            events = (
                (
                    CashEvent(
                        row["id"],
                        row["event"],
                        day + timedelta(days=int(row["offset"])),
                        int(row["amount"]),
                        day,
                    ),
                )
                if row["event"]
                else ()
            )
            profile = Profile(
                day,
                int(row["balance"]),
                int(row["monthly_expenses"]),
                row["complete"] == "1",
                overdue=row["overdue"] == "1",
                events=events,
            )
            yield (
                row["id"],
                profile,
                int(row["price"]),
                int(row["expected_limit"]),
                row["expected_reason"],
            )


def evaluation():
    """Decisions against the reference answers, and whether every explanation
    passes the same check that GigaChat answers must pass."""
    cases = list(reference_cases())
    correct = explained = 0
    for _, profile, price, limit, reason in cases:
        result = assess(profile, price)
        correct += (result.limit, result.reason, result.approved) == (
            limit,
            reason,
            reason == "approved",
        )
        cause, guidance = decision_parts(profile, price, result)
        limit_text = limit_sentence(result.forecast)
        details = (guidance + " " + limit_text).removesuffix(".").split(". ")
        explained += (
            check_sentence(cause, cause, KEEP[result.reason], reason=result.reason) is None
            and bool(guidance)
            and all(check_sentence(line + ".", line + ".") is None for line in details)
        )
    return {"correct": correct, "explained": explained, "total": len(cases)}
