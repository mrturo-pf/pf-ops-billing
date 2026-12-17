"""Report rules: window, query, row validation, settled days, periods, thresholds."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from pf_ops_billing.config import Threshold
from pf_ops_billing.errors import ReportError

SANTIAGO = ZoneInfo("America/Santiago")
MAX_BYTES_BILLED = 1024**3
PARTITION_MARGIN_DAYS = 2
SETTLE_DELAY = timedelta(hours=24)
STALE_AFTER = timedelta(hours=48)

QUERY = """
SELECT
  DATE(usage_start_time, 'America/Santiago') AS usage_day,
  service.id AS service_id,
  service.description AS service_description,
  currency,
  SUM(
    CAST(cost AS NUMERIC)
    + IFNULL((SELECT SUM(CAST(c.amount AS NUMERIC)) FROM UNNEST(credits) AS c), 0)
  ) AS net_cost,
  MAX(export_time) AS last_export_time
FROM `{table}`
WHERE _PARTITIONTIME >= TIMESTAMP(DATE_SUB(@window_start, INTERVAL {margin} DAY))
  AND DATE(usage_start_time, 'America/Santiago') >= @window_start
  AND DATE(usage_start_time, 'America/Santiago') < @window_end
GROUP BY usage_day, service_id, service_description, currency
"""


def build_query(table: str) -> str:
    """Return the query text; ``table`` is already validated by the config."""
    return QUERY.format(table=table, margin=PARTITION_MARGIN_DAYS)


def window_for(report_date: date) -> tuple[date, date]:
    """Return ``[start, end)``: earliest of month start, ISO Monday and R-8."""
    y = report_date - timedelta(days=1)
    start = min(
        y.replace(day=1),
        y - timedelta(days=y.weekday()),
        report_date - timedelta(days=8),
    )
    return start, report_date


@dataclass(frozen=True)
class Row:
    """One validated export row (already grouped by day and service)."""

    day: date
    service_id: str
    name: str
    net: Decimal


def _schema() -> ReportError:
    return ReportError(500, "export_schema_invalid")


def parse_rows(raw: Iterable[Mapping[str, Any]]) -> tuple[list[Row], datetime | None]:
    """Validate rows; return them with the watermark (latest ``export_time``)."""
    rows: list[Row] = []
    watermark: datetime | None = None
    currencies: list[str] = []
    for item in raw:
        try:
            day, sid, name = (
                item["usage_day"],
                item["service_id"],
                item["service_description"],
            )
            currency, net, exported = (
                item["currency"],
                item["net_cost"],
                item["last_export_time"],
            )
        except (KeyError, TypeError):
            raise _schema() from None
        if (
            type(day) is not date
            or not all(isinstance(v, str) for v in (sid, name, currency))
            or not isinstance(net, Decimal)
            or not net.is_finite()
            or not isinstance(exported, datetime)
            or exported.utcoffset() is None
        ):
            raise _schema()
        rows.append(Row(day, sid, name, net))
        currencies.append(currency)
        watermark = exported if watermark is None else max(watermark, exported)
    if any(currency != "CLP" for currency in currencies):
        raise ReportError(500, "currency_mismatch")
    return rows, watermark


def whole_pesos(value: Decimal) -> int:
    """Round once to whole pesos, half up."""
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass
class Period:
    """The sums of one period instance."""

    key: str
    title: str
    days: list[date]
    totals: dict[str, Decimal] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    present: int = 0

    @property
    def missing(self) -> int:
        """Return how many days of the period have no rows."""
        return len(self.days) - self.present

    @property
    def total(self) -> int:
        """Return the rounded total."""
        return whole_pesos(sum(self.totals.values(), Decimal(0)))

    def figure(self, scope: str) -> int | None:
        """Return the rounded figure of a scope, ``None`` when it has no rows."""
        if scope == "total":
            return self.total
        value = self.totals.get(scope.removeprefix("service:"))
        return None if value is None else whole_pesos(value)


def _period(key: str, title: str, days: list[date], rows: list[Row]) -> Period:
    period = Period(key, title, days)
    wanted = set(days)
    seen: set[date] = set()
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for row in rows:
        if row.day in wanted:
            seen.add(row.day)
            totals[row.service_id] += row.net
            period.names[row.service_id] = row.name
    period.totals = dict(totals)
    period.present = len(seen)
    return period


def _span(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def day_settled(day: date, report_date: date, watermark: datetime | None) -> bool:
    """Whether ``day`` is old enough and the watermark is 24 h past its end."""
    if watermark is None or day > report_date - timedelta(days=2):
        return False
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=SANTIAGO)
    return watermark >= end.astimezone(UTC) + SETTLE_DELAY


@dataclass(frozen=True)
class Alert:
    """The highest crossed threshold of one period instance and scope."""

    period: Period
    threshold: Threshold
    figure: int


@dataclass
class Report:
    """Everything the email and the response need."""

    report_date: date
    yesterday: date
    settled: Period | None
    yesterday_period: Period | None
    week: Period
    month: Period
    alerts: list[Alert]
    services: dict[str, str]
    missing_days: int
    provisional_days: int
    watermark: datetime | None
    stale: bool
    unmatched: int = 0  # service scopes of the thresholds with no export rows

    @property
    def critical(self) -> int:
        """Return how many alerts are critical."""
        return sum(a.threshold.severity == "critical" for a in self.alerts)


def _alerts(thresholds: Iterable[Threshold], periods: list[Period]) -> list[Alert]:
    ladders: dict[tuple[str, str], list[Threshold]] = defaultdict(list)
    for threshold in thresholds:
        ladders[(threshold.period, threshold.scope)].append(threshold)
    alerts = []
    for period in periods:
        for (key, scope), ladder in ladders.items():
            figure = period.figure(scope)
            if key != period.key or figure is None:
                continue
            crossed = [t for t in ladder if figure >= t.amount]
            if crossed:
                alerts.append(
                    Alert(period, max(crossed, key=lambda t: t.amount), figure)
                )
    return alerts


def build_report(
    rows: list[Row],
    watermark: datetime | None,
    thresholds: Iterable[Threshold],
    now: datetime,
) -> Report:
    """Apply the period, settled-day (option C) and threshold rules."""
    thresholds = list(thresholds)
    r = now.astimezone(SANTIAGO).date()
    y = r - timedelta(days=1)
    present = {row.day for row in rows}
    settled_day = next(
        (
            d
            for d in (r - timedelta(days=i) for i in range(2, 9))
            if d in present and day_settled(d, r, watermark)
        ),
        None,
    )
    week = _period(
        "weekly", "Week to date", _span(y - timedelta(days=y.weekday()), y), rows
    )
    month = _period("monthly", "Month to date", _span(y.replace(day=1), y), rows)
    settled = (
        None
        if settled_day is None
        else _period("daily", f"Latest settled day {settled_day}", [settled_day], rows)
    )
    yesterday = _period("daily", f"Yesterday {y} (provisional)", [y], rows)
    yesterday_present = yesterday if yesterday.present else None
    instances = [p for p in (settled, yesterday_present, week, month) if p]
    union = _span(min(week.days[0], month.days[0]), y)
    services: dict[str, str] = {}
    for period in (week, month):
        services.update(period.names)
    return Report(
        report_date=r,
        yesterday=y,
        settled=settled,
        yesterday_period=yesterday_present,
        week=week,
        month=month,
        alerts=_alerts(thresholds, instances),
        services=services,
        missing_days=sum(d not in present for d in union),
        provisional_days=sum(
            d in present and not day_settled(d, r, watermark) for d in union
        ),
        watermark=watermark,
        stale=watermark is None or watermark < now - STALE_AFTER,
        unmatched=len(
            {
                t.scope
                for t in thresholds
                if t.scope != "total"
                and t.scope.removeprefix("service:") not in services
            }
        ),
    )
