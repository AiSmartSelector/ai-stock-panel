"""Share a single public scan across Flask requests."""
from collections import Counter
from datetime import datetime
import logging
from threading import Lock, Thread
from time import monotonic
from providers.feeds import CN

from .engine import scan_all, strategy_catalog
from providers.screen_data import cached_total

_lock = Lock()
_result = {"items": [], "count": 0, "updated_at": "", "trade_date": "", "universe": 0, "total": 0}
_status = {"running": False, "progress": "", "error": "", "scan": None}
_next_check = 0


def _progress(done, total, date, phase="读取行情"):
    with _lock:
        _status["progress"] = f"{date} · {phase} {done} / {total}"
        _status["scan"] = dict(done=done, total=total, date=date, phase=phase)


def _run():
    global _result, _next_check
    try:
        result = scan_all(_progress)
    except Exception:
        logging.exception("Strategy scan failed")
        with _lock:
            _status.update(running=False, progress="", scan=None, error="扫描失败，请检查公开行情连接和公式文件")
            _next_check = monotonic() + 120
        return
    with _lock:
        _result = result
        _status.update(running=False, progress="", scan=None, error="")
        _next_check = monotonic() + (3600 if datetime.now(CN).hour >= 16 else 600)


def snapshot(force=False, include_history=False):
    with _lock:
        if not _status["running"] and (force or monotonic() >= _next_check):
            previous_total = _result.get("total", 0) or cached_total()
            previous_done = _result.get("universe", 0) or previous_total
            _status.update(running=True, progress="正在获取 A 股列表",
                           scan=dict(done=previous_done, total=previous_total,
                                     date=_result.get("trade_date", ""), phase="获取 A 股列表"), error="")
            Thread(target=_run, daemon=True).start()
        result = {**_result, **_status}
        if not include_history:
            result.pop("history", None)
        return result


def scan_recent(days=7):
    result = snapshot(include_history=True)
    history = result.pop("history", {})
    dates = result.get("dates", [])[-max(1, min(days, 7)):]
    return {**result, "dates": dates, "items": {day: history[day] for day in dates}}


def selection(group, strategy_id=None):
    result = snapshot()
    counts = Counter(i["strategy_id"] for i in result["items"])
    catalog = [{**s, "count": counts[s["id"]]} for s in strategy_catalog()]
    if strategy_id and not any(s["id"] == strategy_id and group in ("all", s["group"]) for s in catalog):
        raise ValueError("未知策略")
    items = [i for i in result["items"] if group in ("all", i["group"])
             and (not strategy_id or i["strategy_id"] == strategy_id)]
    return {**result, "catalog": catalog, "items": items, "count": len(items)}
