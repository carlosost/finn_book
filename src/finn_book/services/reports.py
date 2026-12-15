from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select

from finn_book.db.engine import Database
from finn_book.db.models import Category, Entry
from finn_book.domain import dates
from finn_book.services.categories import Kind
from finn_book.services.entries import EntryFilter


@dataclass
class Totals:
    income_paid: int = 0
    income_pending: int = 0
    expense_paid: int = 0
    expense_pending: int = 0

    @property
    def income(self) -> int:
        return self.income_paid + self.income_pending

    @property
    def expense(self) -> int:
        return self.expense_paid + self.expense_pending

    @property
    def balance(self) -> int:
        """What actually happened: settled entries only."""
        return self.income_paid - self.expense_paid

    @property
    def projected(self) -> int:
        return self.income - self.expense

    def add(self, kind: Kind, settled: bool, cents: int) -> None:
        if kind is Kind.INCOME:
            if settled:
                self.income_paid += cents
            else:
                self.income_pending += cents
        elif settled:
            self.expense_paid += cents
        else:
            self.expense_pending += cents


@dataclass
class Report:
    overall: Totals
    selected: Totals = field(default_factory=Totals)
    months: list[tuple[date, int, int]] = field(default_factory=list)
    accumulated: list[tuple[date, int, int, int]] = field(default_factory=list)
    income_by_category: list[tuple[str, int]] = field(default_factory=list)
    expense_by_category: list[tuple[str, int]] = field(default_factory=list)


def overall_totals(db: Database) -> Totals:
    with db.read() as session:
        query = (
            # Summed here, not in SQL: SUM overflows at 64 bits.
            select(Category.kind, Entry.date, Entry.settled, Entry.amount_cents).select_from(Entry).join(Category)
        )
        totals, today = Totals(), dates.today()
        for kind, day, settled, cents in session.execute(query):
            totals.add(Kind(kind), settled and day <= today, int(cents))
        return totals


def build_report(db: Database, filters: EntryFilter) -> Report:
    report = Report(overall_totals(db))
    today = dates.today()
    months: dict[date, list[int]] = defaultdict(lambda: [0, 0])
    days: dict[date, list[int]] = defaultdict(lambda: [0, 0])
    groups: tuple[dict[str, int], dict[str, int]] = (defaultdict(int), defaultdict(int))

    with db.read() as session:
        query = (
            select(Entry.date, Category.kind, Category.name, Entry.settled, Entry.amount_cents)
            .select_from(Entry)
            .join(Category)
            .where(*filters.clauses())
        )
        for day, kind, name, settled, cents in session.execute(query):
            report.selected.add(Kind(kind), settled and day <= today, cents)
            side = 0 if kind == Kind.INCOME else 1
            months[day.replace(day=1)][side] += cents
            days[day][side] += cents
            groups[side][name] += cents

    if months:
        month, last = min(months), max(months)
        while month <= last:
            report.months.append((month, *_pair(months.get(month, [0, 0]))))
            month = date(month.year + month.month // 12, month.month % 12 + 1, 1)
    income = expense = 0
    for day, values in sorted(days.items()):
        income += values[0]
        expense += values[1]
        report.accumulated.append((day, income, expense, income - expense))
    report.income_by_category = sorted(groups[0].items(), key=lambda item: -item[1])
    report.expense_by_category = sorted(groups[1].items(), key=lambda item: -item[1])
    return report


def _pair(values: list[int]) -> tuple[int, int]:
    return values[0], values[1]
