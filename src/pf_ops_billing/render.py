"""Build the report email (plain text and escaped HTML) from a ``Report``."""

from __future__ import annotations

import html
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

from pf_ops_billing.report import SANTIAGO, Period, Report

CAVEAT = "Provisional figures may change until the invoice closes."
FOOTNOTES = (
    "Days follow America/Santiago; the console uses US Pacific days, so figures can "
    "differ slightly.",
    "Per-service figures are rounded independently, so their sum can differ from the "
    "total by a few pesos.",
)


@dataclass
class Section:
    """A titled table with notes."""

    title: str
    header: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    notes: tuple[str, ...] = ()


def pesos(value: int) -> str:
    """Format whole pesos with a thousands separator."""
    return f"{value:,}"


def _period_section(period: Period) -> Section:
    rows = tuple(
        (period.names[sid], sid, pesos(figure))
        for sid in sorted(period.totals, key=lambda s: (period.names[s], s))
        if (figure := period.figure(f"service:{sid}")) is not None
    )
    notes = [CAVEAT]
    total = pesos(period.total) if period.present else "missing"
    if period.missing and (len(period.days) > 1 or period.key != "daily"):
        notes.insert(0, f"{period.missing} of {len(period.days)} days missing")
    return Section(
        period.title,
        ("Service", "Service ID", "Net CLP"),
        (*rows, ("Total", "", total)),
        tuple(notes),
    )


def _alert_rows(report: Report) -> tuple[tuple[str, ...], ...]:
    rows = []
    for alert in report.alerts:
        scope = alert.threshold.scope
        if scope != "total":
            sid = scope.removeprefix("service:")
            scope = f"{alert.period.names[sid]} ({sid})"
        rows.append(
            (
                alert.threshold.severity,
                alert.period.title,
                scope,
                pesos(alert.threshold.amount),
                pesos(alert.figure),
            )
        )
    return tuple(rows)


def sections(report: Report) -> list[Section]:
    """Return the report as ordered sections."""
    out = []
    if report.stale:
        last = report.watermark
        when = "no export rows in the window"
        if last is not None:
            when = f"last export {last.astimezone(SANTIAGO).date()}"
        out.append(Section("Stale export", notes=(when,)))
    if report.alerts:
        header = ("Severity", "Period", "Scope", "Threshold", "Figure")
        out.append(Section("Alerts", header, _alert_rows(report)))
    if report.settled is None:
        out.append(
            Section("Latest settled day", notes=("no settled day in the last 7 days",))
        )
    else:
        out.append(_period_section(report.settled))
    if report.yesterday_period is None:
        out.append(
            Section(
                f"Yesterday {report.yesterday}",
                notes=("missing (not yet exported)", CAVEAT),
            )
        )
    else:
        out.append(_period_section(report.yesterday_period))
    out += [_period_section(report.week), _period_section(report.month)]
    out.append(Section("Notes", notes=FOOTNOTES))
    return out


def _text(heading: str, parts: list[Section]) -> str:
    lines = [heading, ""]
    for section in parts:
        lines.append(section.title)
        lines += [" | ".join(row) for row in (section.header, *section.rows) if row]
        lines += [f"- {note}" for note in section.notes]
        lines.append("")
    return "\n".join(lines)


def _html(heading: str, parts: list[Section]) -> str:
    esc = html.escape
    body = [f"<h2>{esc(heading)}</h2>"]
    for section in parts:
        body.append(f"<h3>{esc(section.title)}</h3>")
        if section.rows:
            cells = [("th", section.header), *(("td", row) for row in section.rows)]
            body.append("<table>")
            for tag, row in cells:
                body.append(
                    "<tr>" + "".join(f"<{tag}>{esc(c)}</{tag}>" for c in row) + "</tr>"
                )
            body.append("</table>")
        body += [f"<p>{esc(note)}</p>" for note in section.notes]
    return "<html><body>" + "".join(body) + "</body></html>"


def build_message(
    report: Report, *, request_id: str, smtp: dict[str, Any]
) -> EmailMessage:
    """Return the email: one recipient, no amount in the subject."""
    subject = f"[PF] Cloud cost {report.report_date} {request_id}"
    if report.stale:
        subject = f"[stale] {subject}"
    if report.critical:
        subject = f"[critical] {subject}"
    heading = f"Cloud cost report {report.report_date}"
    parts = sections(report)
    message = EmailMessage()
    message["From"] = smtp["from"]
    message["To"] = smtp["to"]
    message["Subject"] = subject
    message.set_content(_text(heading, parts))
    message.add_alternative(_html(heading, parts), subtype="html")
    return message
