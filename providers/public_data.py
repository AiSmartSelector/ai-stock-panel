"""Public quotes and local market statistics."""
from functools import lru_cache
from typing import Any

import pandas as pd
from pypinyin import Style, pinyin

from .feeds import feed


@lru_cache(maxsize=12000)
def _initials(name):
    return tuple(frozenset(pinyin(char, style=Style.FIRST_LETTER, heteronym=True)[0])
                 for char in name if char.isalnum())


def search_stocks(rows, query):
    query = "".join(c for c in query.casefold() if c.isalnum())
    if not query:
        return []
    matches = []
    for item in rows:
        code, name = item["code"], item["name"]
        normalized = "".join(c for c in name.casefold() if c.isalnum())
        ranks = [0 if field == query else 1 if field.startswith(query) else 2
                 for field in (code, normalized) if query in field]
        if query.isascii() and not query.isdigit():
            letters = _initials(normalized)
            for start in range(len(letters) - len(query) + 1):
                if all(c in letters[start + i] for i, c in enumerate(query)):
                    ranks.append(0 if len(query) == len(letters) else 1 if start == 0 else 2)
                    break
        # An ex-dividend prefix can truncate the last character in the public feed.
        # Offer the visible prefix as a candidate, never infer the missing name.
        if not ranks and normalized.startswith(("xd", "xr", "dr")):
            prefix = normalized[2:]
            if len(prefix) >= 3 and len(query) > len(prefix) and (query.startswith(prefix) or all(
                    query[i] in choices for i, choices in enumerate(_initials(prefix)))):
                ranks.append(3)
        if ranks:
            matches.append((min(ranks), code, name))
    return [dict(code=code, name=name, **({"partial": True} if rank == 3 else {}))
            for rank, code, name in sorted(matches)[:20]]


def stock_universe():
    return [{"code": row["code"], "name": row["name"], "industry": "A股"}
            for row in feed("quotes")["items"]]


def quote_for(code: str, name: str, industry: str, frame: pd.DataFrame) -> dict[str, Any]:
    last = frame.iloc[-1]
    previous = frame.iloc[-2]
    change = (last.close / previous.close - 1) * 100 if previous.close else 0
    return {"code": code, "name": name, "industry": industry,
            "price": round(float(last.close), 2), "change_pct": round(change, 2),
            "volume": int(float(last.volume)), "trade_date": str(last.date)[:10]}


def limit_counts(rows):
    # Estimate from the exchange board and previous settlement, excluding new listings.
    up = down = broken = 0
    if not rows:
        return dict(limit_up=None, limit_down=None, broken=None)
    for row in rows:
        name, code = row["name"].upper(), row["code"]
        if name.startswith(("N", "C")) or not row.get("volume"):
            continue
        rate = (30 if row["symbol"].startswith("bj") else 20 if code.startswith(("30", "68"))
                else 5 if "ST" in name else 10)
        base = round(float(row["settlement"] or 0) * 100)
        if not base:
            continue
        upper = (base * (100 + rate) + 50) // 100
        lower = (base * (100 - rate) + 50) // 100
        price = round(float(row["trade"] or 0) * 100)
        up += price == upper
        down += price == lower
        broken += round(float(row["high"] or 0) * 100) == upper and price < upper
    return dict(limit_up=up, limit_down=down, broken=broken)


def market_quotes(data) -> dict[str, Any]:
    rows = [r for r in data["items"] if float(r.get("volume") or 0) > 0 and r.get("trade")]
    changes = [float(row["changepercent"] or 0) for row in rows]
    breadth = {key: count if changes else None for key, count in (
        ("up", sum(v > 0 for v in changes)), ("down", sum(v < 0 for v in changes)), ("flat", changes.count(0)))}
    breadth.update(limit_counts(rows))
    quotes = [dict(code=row["code"], name=row["name"], industry="A股", price=float(row["trade"]),
                   change_pct=float(row["changepercent"] or 0), volume=int(row["volume"]),
                   trade_date=row["ticktime"]) for row in sorted(rows, key=lambda r: float(r.get("amount") or 0), reverse=True)[:20]]
    return dict(updated_at=data["updated_at"], error=data["error"],
                breadth=breadth, quotes=quotes)


def market_snapshot(force=False) -> dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=3) as pool:
        data, flows, indices = pool.map(lambda key: feed(key, force), ("quotes", "flows", "indices"))
    errors = [r["source"] + " " + r["error"] + " " + r["updated_at"] for r in (data, flows, indices) if r["error"]]
    return {**market_quotes(data), "source": "新浪 · 腾讯 · 东方财富", "error": " · ".join(errors),
            "indices": indices["items"], "industry_flow": flows["items"],
            "trade_date": indices["items"][0]["date"] if indices["items"] else ""}
