"""Public A-share quotes and daily bars for local screening."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from .feeds import CN, feed
import json
from pathlib import Path
import sqlite3
import threading
import time
import zlib

import requests
import numpy as np
import pandas as pd

CACHE = Path(__file__).resolve().parents[1] / "data" / "screen.sqlite"
LIST_URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center."
KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
_local = threading.local()


def _get(url, **params):
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    for attempt in range(3):
        try:
            response = _local.session.get(url, params=params, timeout=6)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise
            time.sleep(0.5 + attempt)


def fetch_quotes():
    total = int(_get(LIST_URL + "getHQNodeStockCount", node="hs_a"))
    stocks = {}
    for page in range(1, (total + 79) // 80 + 1):
        rows = _get(LIST_URL + "getHQNodeData", page=page, num=80, sort="symbol", asc=1, node="hs_a")
        for row in rows or []:
            stocks[row["symbol"]] = row
    if not stocks:
        raise ValueError("未取得 A 股列表")
    return list(stocks.values())


def universe():
    result = feed("quotes")
    rows = result["items"]
    if not rows:
        raise ValueError("未取得 A 股列表")
    rows = sorted(rows, key=lambda row: float(row["changepercent"] or 0), reverse=True)
    return [row["symbol"] for row in rows], len(rows)


def fetch_bars(symbol):
    try:
        data = _get(KLINE_URL, param=f"{symbol},day,,,360,qfq")["data"][symbol]
        rows = data.get("qfqday") or data["day"]
        quote = data["qt"][symbol]
        if not rows or quote[2] != symbol[2:]:
            return None
        shares = float(quote[72] or 0) if len(quote) > 72 else 0
        payload = json.dumps([quote[1], shares, rows], separators=(",", ":")).encode()
        return rows[-1][0], zlib.compress(payload, 1)
    except (requests.RequestException, KeyError, TypeError, ValueError, IndexError):
        return None


def connect():
    CACHE.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(CACHE, timeout=15)
    db.execute("CREATE TABLE IF NOT EXISTS bars(symbol TEXT PRIMARY KEY, day TEXT, stamp REAL, payload BLOB)")
    return db


def cached_total():
    if not CACHE.exists():
        return 0
    try:
        with closing(connect()) as db:
            return int(db.execute("SELECT COUNT(*) FROM bars").fetchone()[0])
    except sqlite3.Error:
        return 0


def refresh(progress):
    symbols, total = universe()
    day = _get(KLINE_URL, param="sh000001,day,,,12,qfq")["data"]["sh000001"]
    dates = sorted({row[0] for row in (day.get("qfqday") or day["day"])})[-7:]
    date = dates[-1]
    now = datetime.now(CN)
    close = datetime.fromisoformat(date).replace(hour=15, minute=10, tzinfo=CN)
    cutoff = close.timestamp() if now >= close else now.timestamp() - 600
    with closing(connect()) as db, ThreadPoolExecutor(max_workers=6) as pool:
        cached = {row[0] for row in db.execute("SELECT symbol FROM bars WHERE day=? AND stamp>=?", (date, cutoff))}
        pending = [s for s in symbols if s not in cached]
        done = len(symbols) - len(pending)
        progress(done, total, date)
        for symbol, result in zip(pending, pool.map(fetch_bars, pending)):
            if result:
                db.execute("INSERT OR REPLACE INTO bars VALUES (?,?,?,?)",
                           (symbol, result[0], time.time(), result[1]))
            done += 1
            if done % 50 == 0:
                db.commit()
                progress(done, total, date)
        db.commit()
        progress(done, total, date)
    return symbols, total, dates, cutoff


def _decode(symbol, payload):
    name, shares, rows = json.loads(zlib.decompress(payload))
    code = symbol[2:]
    board = ("北交所" if symbol.startswith("bj") else "科创板" if code.startswith("68")
             else "创业板" if code.startswith("30") else "沪市主板" if symbol.startswith("sh") else "深市主板")
    stock = {"code": code, "name": name, "industry": board, "shares": shares}
    # Tencent units are lots, percent, and CNY 10,000. Chart indicators expect shares and CNY.
    values = np.array([[*r[1:6], r[8] or np.nan, r[7] or np.nan] for r in rows], dtype=float)
    values[:, 4] *= 100
    values[:, 5] *= 10000
    values[:, 6] /= 100
    valid = np.isfinite(values[:, :5]).all(axis=1) & (values[:, 1] > 0) & (values[:, 4] > 0)
    dates = np.array([r[0] for r in rows])
    frame = pd.DataFrame(values[valid], columns=["open", "close", "high", "low", "volume", "amount", "turnover"])
    frame["date"] = dates[valid]
    return stock, frame


def histories(symbols, dates, cutoff):
    allowed = set(symbols)
    with closing(connect()) as db:
        for symbol, payload in db.execute("SELECT symbol,payload FROM bars WHERE day BETWEEN ? AND ? AND stamp>=?", (dates[0], dates[-1], cutoff)):
            if symbol not in allowed:
                continue
            try:
                stock, frame = _decode(symbol, payload)
            except (ValueError, TypeError, IndexError):
                continue
            if len(frame) >= 2 and frame.date.iat[-1] in dates:
                yield stock, frame


def cached_stock(code, date):
    if not CACHE.exists():
        return None
    with closing(connect()) as db:
        row = db.execute("SELECT symbol,payload FROM bars WHERE substr(symbol,3)=? AND day=?", (code, date)).fetchone()
    if row:
        try:
            stock, frame = _decode(*row)
            if len(frame) >= 2 and frame.date.iat[-1] == date:
                return stock, frame
        except (ValueError, TypeError, IndexError):
            pass
    return None
