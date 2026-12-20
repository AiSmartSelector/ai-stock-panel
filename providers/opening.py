"""Capture publicly published opening quotes after 09:26, Beijing time."""
from datetime import datetime
import json
import logging
from pathlib import Path
from threading import Event, Lock, Thread

from .feeds import CN, feed

PATH = Path(__file__).resolve().parents[1] / "data" / "cache" / "opening.json"
_lock = Lock()
_started = False
_stop = Event()
_status = "等待北京时间 09:26"


def load():
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def capture(now=None):
    """Retry throughout 09:26–09:30, confirm today's session using public timestamps."""
    global _status
    now = now or datetime.now(CN)
    day = now.date().isoformat()
    if now.weekday() >= 5 or not "09:26" <= now.strftime("%H:%M") < "09:30":
        return
    with _lock:
        if load().get("date") == day:
            _status = "今日 09:26 行情已抓取"
            return
        _status = "正在核对交易日并抓取公开行情"
        indices = feed("indices", force=True)
        if indices["error"] or not any(row["date"] == day for row in indices["items"]):
            _status = "等待公开接口确认当日交易行情，09:30 前重试"
            return
        quotes = feed("quotes", force=True)
        if quotes["error"]:
            _status = quotes["error"] + "，09:30 前重试"
            return
        rows = [row for row in quotes["items"] if row.get("ticktime", "") >= "09:25:00"
                and float(row.get("trade") or 0) > 0]
        if not rows:
            _status = "报价时间尚未达到 09:25，09:30 前重试"
            return
        payload = dict(date=day, captured_at=datetime.now(CN).strftime("%Y-%m-%d %H:%M:%S"),
                       source=quotes["source"], items=rows)
        PATH.parent.mkdir(parents=True, exist_ok=True)
        temp = PATH.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temp.replace(PATH)
        _status = "今日 09:26 行情已抓取"


def snapshot(candidates):
    saved = load()
    today = datetime.now(CN).date().isoformat()
    quotes = {row["code"]: row for row in saved.get("items", [])}
    items = []
    seen = set()
    for hit in candidates:
        code = hit["code"]
        row = quotes.get(code)
        if code in seen or not row:
            continue
        seen.add(code)
        items.append({**hit, "signal_date": hit["trade_date"], "price": float(row["trade"]),
                      "change_pct": float(row["changepercent"] or 0), "volume": int(row["volume"]),
                      "quote_time": row["ticktime"], "trade_date": saved["date"]})
        if len(items) == 8:
            break
    return {**saved, "items": items, "status": _status if saved.get("date") != today else "今日行情已抓取",
            "is_today": saved.get("date") == today, "count": len(saved.get("items", [])),
            "schedule": "北京时间 09:26 触发，失败重试至 09:30"}


def _run():
    while not _stop.is_set():
        try:
            capture()
        except Exception:
            logging.exception("Opening snapshot failed")
        _stop.wait(20)


def start():
    global _started
    with _lock:
        if not _started:
            _started = True
            Thread(target=_run, daemon=True, name="opening-quotes").start()
