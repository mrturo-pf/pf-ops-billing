"""Strict, fail-closed parsing of the Parameter Manager payload and the SMTP secret."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, NoReturn

from pf_ops_billing.errors import ReportError

PERIODS = frozenset({"daily", "weekly", "monthly"})
SEVERITIES = frozenset({"warning", "critical"})
MAX_AMOUNT = 10**12
_TABLE = re.compile(
    r"[a-z][a-z0-9-]{4,28}[a-z0-9]\.[A-Za-z0-9_]{1,1024}\.[A-Za-z0-9_]{1,1024}"
)
_SCOPE = re.compile(r"service:[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}")
_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+")
_SMTP_KEYS = {"host", "port", "username", "password", "from", "to"}
_THRESHOLD_KEYS = {"period", "scope", "severity", "amount_clp"}
_CONFIG_KEYS = {"schema_version", "export_table", "currency", "thresholds"}


@dataclass(frozen=True)
class Threshold:
    """One validated threshold."""

    period: str
    scope: str
    severity: str
    amount: int


@dataclass(frozen=True)
class ReportConfig:
    """The validated Parameter Manager payload."""

    export_table: str
    thresholds: tuple[Threshold, ...]


def _invalid() -> ReportError:
    return ReportError(500, "config_invalid")


def _reject(_: str) -> NoReturn:
    raise ValueError("number form not allowed")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def _load(text: str | None) -> Any:
    """Parse strict JSON: no duplicate keys, floats, NaN or Infinity."""
    if text is None:
        raise _invalid()
    try:
        return json.loads(
            text,
            parse_float=_reject,
            parse_constant=_reject,
            object_pairs_hook=_no_duplicates,
        )
    except (ValueError, RecursionError):
        raise _invalid() from None


def _is_int(value: Any) -> bool:
    return type(value) is int  # bool is rejected on purpose


def _threshold(item: Any) -> Threshold:
    if not isinstance(item, dict) or set(item) != _THRESHOLD_KEYS:
        raise _invalid()
    scope, amount = item["scope"], item["amount_clp"]
    if (
        not isinstance(item["period"], str)
        or not isinstance(item["severity"], str)
        or item["period"] not in PERIODS
        or item["severity"] not in SEVERITIES
        or not isinstance(scope, str)
        or not (scope == "total" or _SCOPE.fullmatch(scope))
        or not _is_int(amount)
        or not 1 <= amount <= MAX_AMOUNT
    ):
        raise _invalid()
    return Threshold(item["period"], scope, item["severity"], amount)


def _check_ladders(thresholds: list[Threshold]) -> None:
    seen: set[tuple[str, str, int]] = set()
    groups: dict[tuple[str, str], dict[str, list[int]]] = defaultdict(
        lambda: {"warning": [], "critical": []}
    )
    for t in thresholds:
        key = (t.period, t.scope, t.amount)
        if key in seen:
            raise _invalid()
        seen.add(key)
        groups[(t.period, t.scope)][t.severity].append(t.amount)
    for ladder in groups.values():
        warnings, criticals = ladder["warning"], ladder["critical"]
        if warnings and criticals and max(warnings) >= min(criticals):
            raise _invalid()


def parse_config(text: str | None) -> ReportConfig:
    """Return the validated payload or raise ``config_invalid``."""
    data = _load(text)
    if not isinstance(data, dict) or set(data) != _CONFIG_KEYS:
        raise _invalid()
    table, items = data["export_table"], data["thresholds"]
    if (
        not _is_int(data["schema_version"])
        or data["schema_version"] != 1
        or data["currency"] != "CLP"
        or not isinstance(table, str)
        or not _TABLE.fullmatch(table)
        or not isinstance(items, list)
        or not items
    ):
        raise _invalid()
    thresholds = [_threshold(item) for item in items]
    _check_ladders(thresholds)
    return ReportConfig(table, tuple(thresholds))


def parse_smtp(text: str | None) -> dict[str, Any]:
    """Return the validated SMTP secret mapping or raise ``config_invalid``."""
    data = _load(text)
    if not isinstance(data, dict) or set(data) != _SMTP_KEYS:
        raise _invalid()
    texts = (data["host"], data["username"], data["password"])
    addresses = (data["from"], data["to"])
    if (
        not all(isinstance(v, str) and v.strip() for v in texts)
        or not _is_int(data["port"])
        or not 1 <= data["port"] <= 65535
        or not all(isinstance(v, str) and _ADDRESS.fullmatch(v) for v in addresses)
    ):
        raise _invalid()
    return data
