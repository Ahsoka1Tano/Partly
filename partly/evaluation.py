import csv
from pathlib import Path

from .risk import DEFAULT_RULES, Profile, assess


def reference_cases():
    with (
        Path(__file__)
        .with_name("reference_cases.csv")
        .open(newline="", encoding="utf-8") as file
    ):
        for row in csv.DictReader(file):
            profile = Profile(
                *(int(row[key]) for key in ("income", "expenses", "balance", "debt")),
                row["overdue"] == "1",
                row["paid_late"] == "1",
            )
            yield (
                row["id"],
                profile,
                int(row["price"]),
                int(row["expected_limit"]),
                row["expected_reason"],
            )


def evaluation():
    cases = list(reference_cases())
    correct = 0
    for _, profile, price, limit, reason in cases:
        result = assess(profile, price, DEFAULT_RULES)
        correct += (result.limit, result.reason, result.approved) == (
            limit,
            reason,
            reason == "approved",
        )
    return {"correct": correct, "total": len(cases)}
