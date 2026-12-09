"""Daily electricity usage from Home Assistant.

The CSG Home Assistant integration exposes one sensor per measure and stores
the useful chart series in entity attributes (``this_month_by_day``,
``last_month_by_day`` and ``this_year_by_month``).  This widget deliberately
uses those source arrays. Tesserae administrators can also configure other
sensor entities and attribute names once for use on multiple dashboards.

No full account or meter identifier is returned to the browser.  The editor
may use the discovered entity prefix as an option value, but rendered data only
contains a masked label (last four digits) or a user supplied label.
"""

from __future__ import annotations

import math
import re
import time
from calendar import monthrange
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

try:
    from flask import Blueprint, abort, current_app, flash, has_app_context, redirect
    from flask import render_template, request, url_for
except ModuleNotFoundError:  # pragma: no cover - unit tests patch _core()
    current_app = None


ENTITY_PREFIX = "sensor.csgaccount_"
KNOWN_SUFFIXES = (
    "this_month_total_usage", "last_month_total_usage", "last_month_total_cost",
    "this_year_total_usage", "this_year_total_cost", "last_year_total_usage",
    "last_year_total_cost", "latest_day_kwh", "yesterday_kwh", "arrears", "balance",
)
STATUS_ENTITIES = {"arrears": "sensor.electricity_arrears_status", "data": "sensor.electricity_data_status"}
MISSING = {"", "unknown", "unavailable", "none", "null"}
SOURCES_SECTION = "ha_csg_energy_sources"
SOURCE_PREFIX = "source:"
SOURCE_DEFAULTS = {
    "current_attribute": "this_month_by_day",
    "previous_attribute": "last_month_by_day",
    "date_field": "date",
    "kwh_field": "kwh",
    "bill_month_attribute": "billing_month",
}
SOURCE_ENTITIES = {
    "this_month_total_usage": "current_entity",
    "last_month_total_usage": "previous_entity",
    "last_month_total_cost": "bill_entity",
}
SENSOR_ID = re.compile(r"sensor\.[a-z0-9_]+")


def _core() -> Any:
    if current_app is None:
        return None
    plugin = current_app.config["PLUGIN_REGISTRY"].get("ha_core")
    return plugin.server_module if plugin is not None else None


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.casefold() in MISSING else text


def _number(value: Any) -> float | None:
    text = _clean(value)
    if not text:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _rounded(value: Any, digits: int = 2) -> float | None:
    number = _number(value)
    return round(number, digits) if number is not None else None


def _attributes(state: dict[str, Any] | None) -> dict[str, Any]:
    attrs = (state or {}).get("attributes") or {}
    return attrs if isinstance(attrs, dict) else {}


def _split_entity(entity_id: str) -> tuple[str, str] | None:
    if not entity_id.startswith(ENTITY_PREFIX):
        return None
    for suffix in KNOWN_SUFFIXES:
        marker = f"_{suffix}"
        if entity_id.endswith(marker):
            return entity_id[: -len(marker)], suffix
    return None


def _discover_accounts(states: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    accounts: dict[str, dict[str, dict[str, Any]]] = {}
    for state in states:
        entity_id = str(state.get("entity_id") or "")
        parsed = _split_entity(entity_id)
        if parsed is None:
            continue
        account, suffix = parsed
        accounts.setdefault(account, {})[suffix] = state
    return accounts


def _masked_account(account: str) -> str:
    digits = re.findall(r"\d+", account)
    tail = digits[-1][-4:] if digits else "GRID"
    return f"CSG •••• {tail}"


def _configured_sources() -> dict[str, dict[str, str]]:
    if current_app is None or not has_app_context():
        return {}
    store = current_app.config.get("SETTINGS_STORE")
    entries = store.get_section(SOURCES_SECTION) if store is not None else {}
    return {
        source_id: source for source_id, source in entries.items()
        if isinstance(source, dict) and isinstance(source.get("label"), str)
    }


def choices(name: str) -> list[dict[str, Any]]:
    if name != "account":
        return []
    configured = [
        {"value": f"{SOURCE_PREFIX}{source_id}", "label": source["label"]}
        for source_id, source in _configured_sources().items()
    ]
    configured.sort(key=lambda row: row["label"].casefold())
    core = _core()
    if core is None:
        return configured
    try:
        accounts = _discover_accounts(core.get_states())
    except Exception:
        return configured or [{"value": "", "label": "Home Assistant unavailable", "note": True}]
    if not configured and not accounts:
        return [{"value": "", "label": "No China Southern Grid account found", "note": True}]
    return configured + [
        {"value": account, "label": _masked_account(account)}
        for account in sorted(accounts)
    ]


def _normalise_days(raw: Any, *, date_field: str = "date", kwh_field: str = "kwh") -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    by_date: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        date = _clean(item.get(date_field))
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            continue
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            continue
        kwh = _rounded(item.get(kwh_field))
        if kwh is not None and kwh >= 0:
            by_date[date] = {"date": date, "kwh": kwh}
    return [by_date[date] for date in sorted(by_date)]


def _normalise_months(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    by_month: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        month = _clean(item.get("month"))
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            continue
        by_month[month] = {
            "month": month,
            "charge": _rounded(item.get("charge")),
            "kwh": _rounded(item.get("kwh")),
        }
    return [by_month[month] for month in sorted(by_month)]


def _state_value(account: dict[str, dict[str, Any]], suffix: str) -> float | None:
    return _rounded((account.get(suffix) or {}).get("state"))


def _usage_total(state: dict[str, Any] | None) -> float | None:
    unit = _clean(_attributes(state).get("unit_of_measurement"))
    return _rounded((state or {}).get("state")) if unit.casefold() in {"", "kwh"} else None

def _sum(items: list[dict[str, Any]], field: str) -> float | None:
    values = [item.get(field) for item in items if item.get(field) is not None]
    return round(sum(values), 2) if values else None


def _mean(items: list[dict[str, Any]], field: str) -> float | None:
    values = [item.get(field) for item in items if item.get(field) is not None]
    return round(sum(values) / len(values), 2) if values else None


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lower = int(math.floor(pos))
    upper = int(math.ceil(pos))
    if lower == upper:
        return ordered[lower]
    weight = pos - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _window(current: list[dict[str, Any]], previous: list[dict[str, Any]], raw: Any) -> list[dict[str, Any]]:
    value = _clean(raw).lower() or "14"
    if value in {"month", "current_month"}:
        return current
    try:
        limit = max(3, min(62, int(value)))
    except ValueError:
        limit = 14
    rows = sorted(previous + current, key=lambda row: row["date"])
    if not rows:
        return []
    start = (date.fromisoformat(rows[-1]["date"]) - timedelta(days=limit - 1)).isoformat()
    return [row for row in rows if row["date"] >= start]


def _comparison(current: list[dict[str, Any]], previous: list[dict[str, Any]]) -> dict[str, Any]:
    # Compare identical day numbers, never the first N records across gaps.
    now = {row["date"][-2:]: row for row in current}
    before = {row["date"][-2:]: row for row in previous}
    matched = sorted(now.keys() & before.keys())
    current_kwh = _sum([now[day] for day in matched], "kwh")
    previous_kwh = _sum([before[day] for day in matched], "kwh")
    delta = None
    if current_kwh is not None and previous_kwh not in (None, 0):
        delta = round((current_kwh - previous_kwh) / previous_kwh * 100, 1)
    return {"days": len(matched), "current_kwh": current_kwh, "previous_kwh": previous_kwh, "delta_pct": delta}


def _average_comparison(current: list[dict[str, Any]], previous: list[dict[str, Any]], period: str) -> dict[str, Any]:
    """Compare reported current days with a complete previous calendar month."""
    year, month = (int(part) for part in period.split("-"))
    expected = {f"{period}-{day:02d}" for day in range(1, monthrange(year, month)[1] + 1)}
    actual = {row["date"] for row in previous}
    complete = actual == expected and len(previous) == len(expected)
    current_average = sum(row["kwh"] for row in current) / len(current) if current else None
    previous_average = sum(row["kwh"] for row in previous) / len(previous) if complete else None
    delta = None
    if current_average is not None and previous_average not in (None, 0):
        delta = round((current_average / previous_average - 1) * 100, 1)
    return {
        "current_daily_kwh": round(current_average, 2) if current_average is not None else None,
        "previous_daily_kwh": round(previous_average, 2) if previous_average is not None else None,
        "delta_pct": delta,
    }


def _thresholds(series: list[dict[str, Any]], options: dict[str, Any]) -> dict[str, Any]:
    mode = _clean(options.get("threshold_mode")).lower() or "auto"
    values = [float(item["kwh"]) for item in series if item.get("kwh") is not None]
    # Cost thresholds from older canvases are not energy thresholds.
    low = _number(options.get("low_kwh_threshold")) if mode == "manual" else None
    high = _number(options.get("high_kwh_threshold")) if mode == "manual" else None
    if low is None or high is None or low < 0 or high <= low:
        mode = "auto"
        low = _quantile(values, 0.33)
        high = _quantile(values, 0.72)
    low = low if low is not None else 15.0
    high = high if high is not None else 25.0
    return {"mode": mode, "low": round(low, 2), "high": round(max(low + 0.01, high), 2), "unit": "kWh"}


def _today() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def _status(states: list[dict[str, Any]]) -> dict[str, str]:
    by_id = {str(state.get("entity_id") or ""): state for state in states}
    return {
        name: _clean((by_id.get(entity_id) or {}).get("state"))
        for name, entity_id in STATUS_ENTITIES.items()
    }


def fetch(
    options: dict[str, Any], settings: dict[str, Any], *, ctx: dict[str, Any]
) -> dict[str, Any]:
    del settings, ctx
    requested = _clean(options.get("account"))
    uses_configured_source = requested.startswith(SOURCE_PREFIX)
    core = _core()
    if core is None:
        return {"empty": True, "message": "Home Assistant Core plugin is unavailable"}
    try:
        states = core.get_states()
    except Exception as err:
        return {"empty": True, "message": core.coerce_error(err)}

    configured = _configured_sources()
    accounts = _discover_accounts(states)
    source = None
    if uses_configured_source:
        source = configured.get(requested.removeprefix(SOURCE_PREFIX))
        if source is None:
            return {"empty": True, "message": "Selected electricity data source is unavailable"}
        by_id = {state.get("entity_id"): state for state in states}
        account = {
            suffix: by_id[source[field]]
            for suffix, field in SOURCE_ENTITIES.items()
            if source.get(field) and source[field] in by_id
        }
        if not any(field in account for field in ("this_month_total_usage", "last_month_total_usage")):
            return {"empty": True, "message": "Electricity usage sensors for this data source are unavailable"}
        account_label = source["label"]
    else:
        if not accounts:
            message = "Select an electricity data source" if configured else "No China Southern Grid entities found"
            return {"empty": True, "label": "ENERGY//USAGE", "message": message}
        if requested and requested not in accounts:
            return {"error": "Selected electricity account is unavailable"}
        account_key = requested or min(accounts)
        account = accounts[account_key]
        account_label = _masked_account(account_key)

    mapping = SOURCE_DEFAULTS | (source or {})
    current_sensor = account.get("this_month_total_usage")
    previous_sensor = account.get("last_month_total_usage")
    row_fields = {"date_field": mapping["date_field"], "kwh_field": mapping["kwh_field"]}
    current_rows = _normalise_days(_attributes(current_sensor).get(mapping["current_attribute"]), **row_fields)
    previous_rows = _normalise_days(_attributes(previous_sensor).get(mapping["previous_attribute"]), **row_fields)

    today = _today()
    current_month = today.strftime("%Y-%m")
    previous_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    current_days = [
        row for row in current_rows
        if row["date"].startswith(current_month) and row["date"] <= today.isoformat()
    ]
    previous_days = [row for row in previous_rows if row["date"].startswith(previous_month)]
    year_months = _normalise_months(_attributes(account.get("this_year_total_usage")).get("this_year_by_month"))
    if not year_months:
        year_months = _normalise_months(_attributes(account.get("this_year_total_cost")).get("this_year_by_month"))
    visible_series = _window(current_days, previous_days, options.get("window"))
    reported_days = current_days + previous_days
    latest = max(reported_days, key=lambda row: row["date"]) if reported_days else {"date": "", "kwh": None}
    latest_attrs = _attributes(account.get("latest_day_kwh"))
    latest_date = _clean(latest_attrs.get("latest_day_date"))
    latest_kwh = _state_value(account, "latest_day_kwh")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", latest_date) and latest_date > latest["date"] and latest_date <= today.isoformat() and latest_kwh is not None:
        latest = {"date": latest_date, "kwh": latest_kwh}

    billing_attrs = _attributes(account.get("last_month_total_cost"))
    billing_month = _clean(billing_attrs.get(mapping["bill_month_attribute"]))
    last_cost = _state_value(account, "last_month_total_cost") if billing_month == previous_month else None
    if last_cost is None:
        bill = next((row for row in year_months if row["month"] == previous_month), {})
        last_cost = bill.get("charge")
    if source is None:
        month_kwh = _state_value(account, "this_month_total_usage")
        previous_kwh = _state_value(account, "last_month_total_usage")
    else:
        month_kwh = _usage_total(current_sensor)
        previous_kwh = _usage_total(previous_sensor)
    average_comparison = _average_comparison(current_days, previous_days, previous_month)
    custom_label = _clean(options.get("account_label"))
    label = _clean(options.get("label")) or "ENERGY//USAGE"
    if label == "ENERGY//COST":
        label = "ENERGY//USAGE"
    return {
        "label": label,
        "account_label": custom_label or account_label,
        "account_count": len(accounts),
        "latest": latest,
        "month": {
            "period": current_month,
            "total_kwh": month_kwh,
            "series_kwh": _sum(current_days, "kwh"),
            "average_daily_kwh": _mean(current_days, "kwh"),
            "days": len(current_days),
            "comparison": _comparison(current_days, previous_days),
            "average_comparison": average_comparison,
        },
        "previous_month": {
            "period": previous_month,
            "total_kwh": previous_kwh,
            "average_daily_kwh": average_comparison["previous_daily_kwh"],
            "total_cost": last_cost,
            "billing_month": previous_month if last_cost is not None else "",
        },
        "series": visible_series,
        "current_month_days": current_days,
        "previous_month_days": previous_days,
        "year_months": [row for row in year_months if row["month"] < current_month],
        "thresholds": _thresholds(visible_series, options),
        "billing": {"balance": _state_value(account, "balance"), "arrears": _state_value(account, "arrears")},
        "status": _status(states) if source is None else {},
        "updated_at": datetime.now().astimezone().isoformat(),
        "_fetched_at": int(time.time()),
    }


def _source_editor(source_id: str, source: dict[str, str], *, error: str = "") -> str:
    core = _core()
    try:
        states = core.get_states() if core is not None else []
    except Exception:
        states = []
    sensors = []
    for state in states:
        entity = str(state.get("entity_id") or "")
        if SENSOR_ID.fullmatch(entity):
            label = _clean(_attributes(state).get("friendly_name"))
            sensors.append({"value": entity, "label": f"{label} ({entity})" if label else entity})
    sensors.sort(key=lambda sensor: sensor["label"].casefold())
    sources = sorted(_configured_sources().items(), key=lambda item: item[1]["label"].casefold())
    return render_template(
        "ha_csg_energy/sources.html",
        sources=sources,
        source_id=source_id,
        source=SOURCE_DEFAULTS | source,
        sensors=sensors,
        error=error,
    )


def blueprint() -> Blueprint:
    bp = Blueprint(
        "ha_csg_energy_admin",
        __name__,
        root_path=str(Path(__file__).resolve().parent),
        template_folder="templates",
    )

    @bp.get("/")
    def index() -> str:
        source_id = request.args.get("source", "")
        source = _configured_sources().get(source_id)
        if source_id and source is None:
            abort(404)
        return _source_editor(source_id or uuid4().hex, source or {})

    @bp.post("/sources/<source_id>")
    def save(source_id: str):
        if not re.fullmatch(r"[0-9a-f]{32}", source_id):
            abort(404)
        fields = ("label", *SOURCE_ENTITIES.values(), *SOURCE_DEFAULTS)
        source = {
            field: request.form.get(field, SOURCE_DEFAULTS.get(field, "")).strip()
            for field in fields
        }
        if not source["label"] or len(source["label"]) > 80:
            return _source_editor(source_id, source, error="Enter a source name up to 80 characters."), 400
        for field in ("current_entity", "previous_entity", "bill_entity"):
            if field == "bill_entity" and not source[field]:
                continue
            if not SENSOR_ID.fullmatch(source[field]):
                return _source_editor(source_id, source, error="Select valid Home Assistant sensors."), 400
        if any(not source[field] or len(source[field]) > 128 for field in SOURCE_DEFAULTS):
            return _source_editor(source_id, source, error="Enter each attribute and row field name."), 400
        current_app.config["SETTINGS_STORE"].update_item(SOURCES_SECTION, source_id, source)
        flash("Electricity data source saved.", "ok")
        return redirect(url_for("ha_csg_energy_admin.index", source=source_id), code=303)

    @bp.post("/sources/<source_id>/remove")
    def remove(source_id: str):
        if not current_app.config["SETTINGS_STORE"].remove_item(SOURCES_SECTION, source_id):
            abort(404)
        flash("Electricity data source removed.", "ok")
        return redirect(url_for("ha_csg_energy_admin.index"), code=303)

    return bp
