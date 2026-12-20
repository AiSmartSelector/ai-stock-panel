"""Public feeds, with a separate last successful snapshot per source."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import re
from threading import Lock
import time
from urllib.parse import urlsplit

import requests

from providers.seat_labels import identify_seat

CACHE = Path(__file__).resolve().parents[1] / "data" / "cache"
CN = timezone(timedelta(hours=8))
EASTMONEY_DATA = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def _get(url, **params):
    response = requests.get(url, params=params, timeout=(3, 6))
    response.raise_for_status()
    return response.json()


def _time(epoch):
    return datetime.fromtimestamp(int(epoch), CN).strftime("%Y-%m-%d %H:%M:%S")


def _news():
    rows = _get("https://feed.mix.sina.com.cn/api/roll/get", pageid=153, lid=2516,
                num=50, page=1)["result"]["data"]
    items = {}
    for row in rows:
        url = row.get("url") or ""
        title = (row.get("title") or "").strip()
        parsed = urlsplit(url)
        if not title or parsed.scheme not in ("http", "https") or not (parsed.hostname or "").endswith(".sina.com.cn"):
            continue
        stamp = _time(row["ctime"])
        items.setdefault(title, dict(title=title, url=url, published=stamp, time=stamp[11:16],
                                     media=row.get("media_name") or "新浪财经",
                                     tag="公开资讯", impact="观察", stocks=row.get("keywords") or ""))
    return list(items.values())


def _research():
    today = datetime.now(CN).date()
    rows = []
    for page in range(1, 11):
        batch = _get("https://reportapi.eastmoney.com/report/list", pageSize=100, pageNo=page,
                     industryCode="*", industry="*", rating="*", ratingChange="*", qType=0,
                     beginTime=str(today - timedelta(days=90)), endTime=str(today), orgCode="")["data"]
        rows.extend(batch)
        if len(batch) < 100:
            break
    items = {}
    for row in rows:
        key = row.get("infoCode") or ""
        if re.fullmatch(r"AP[0-9]{12,24}", key) and row.get("title"):
            items[key] = dict(id=key, date=row["publishDate"][:10], institution=row.get("orgSName") or row.get("orgName"),
                              title=row["title"], name=row.get("stockName"), code=row.get("stockCode"),
                              industry=row.get("indvInduName") or row.get("industryName") or "",
                              rating=row.get("emRatingName") or "未评级", source="东方财富公开研报",
                              url=f"https://data.eastmoney.com/report/info/{key}.html")
    return list(items.values())


def public_article(url):
    parsed = urlsplit(str(url))
    host = (parsed.hostname or "").lower()
    allowed = host.endswith(".sina.com.cn") or host == "sina.com.cn"
    if not allowed:
        raise ValueError("仅支持新浪公开新闻")
    response = requests.get(url, timeout=(4, 10), headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(response.content, "html.parser")
    for selector in ("article", ".article", ".article-content", ".main-content", "#artibody"):
        node = soup.select_one(selector)
        if node and node.get_text(" ", strip=True):
            return node.get_text("\n", strip=True)[:20000]
    return soup.get_text("\n", strip=True)[:20000]


def _lhb():
    items = []
    days = set()
    for page in range(1, 7):
        result = _get(EASTMONEY_DATA,
                      reportName="RPT_DAILYBILLBOARD_DETAILSNEW", columns="ALL",
                      sortColumns="TRADE_DATE,SECURITY_CODE", sortTypes="-1,1",
                      pageSize=500, pageNumber=page, source="WEB", client="WEB")["result"]
        for row in result["data"]:
            date = row["TRADE_DATE"][:10]
            days.add(date)
            if len(days) > 10:
                return items
            code = row["SECURITY_CODE"]
            amounts = {key: round(float(row[f"BILLBOARD_{key.upper()}_AMT"]) / 1e8, 4)
                       for key in ("buy", "sell", "net")}
            items.append(dict(date=date, code=code, name=row["SECURITY_NAME_ABBR"],
                              reason=row["EXPLANATION"], **amounts,
                              url=f"https://data.eastmoney.com/stock/lhb,{date},{code}.html"))
        if page >= result["pages"]:
            return items
    raise ValueError("incomplete leaderboard")


def _lhb_seats(code, day, side):
    payload = _get(EASTMONEY_DATA, reportName=f"RPT_BILLBOARD_DAILYDETAILS{side.upper()}",
                   columns="ALL", pageSize=500, pageNumber=1, source="WEB", client="WEB",
                   filter=f"(TRADE_DATE='{day}')(SECURITY_CODE=\"{code}\")")
    if payload.get("code") == 9201:
        return []
    result = payload["result"]
    if not payload.get("success") or result["pages"] > 1:
        raise ValueError("incomplete leaderboard seats")
    seats = []
    for row in result["data"]:
        name = str(row.get("OPERATEDEPT_NAME") or "").strip()
        if not name:
            continue
        category = "机构席位" if "机构专用" in name else "公开营业部席位"
        # A public branch name is evidence of a seat, not proof of a person's identity.
        identity = identify_seat(name)
        seats.append(dict(name=name, category=category, identity=identity,
                          reason=row.get("EXPLANATION"), buy=row.get("BUY"),
                          sell=row.get("SELL"), net=row.get("NET")))
    return sorted(seats, key=lambda seat: float(seat[side] or 0), reverse=True)


_lhb_seat_locks = tuple(Lock() for _ in range(8))


def lhb_seats(code, day, reason):
    def fetch():
        with ThreadPoolExecutor(max_workers=2) as pool:
            buy = pool.submit(_lhb_seats, code, day, "buy")
            sell = pool.submit(_lhb_seats, code, day, "sell")
            return [dict(buy=buy.result(), sell=sell.result())]

    key = f"lhb-seats-{day}-{code}"
    lock = _lhb_seat_locks[hash(key) % len(_lhb_seat_locks)]
    result = cached_feed(key, FEEDS["lhb"][0], FEEDS["lhb"][1], fetch, lock)
    seats = result["items"][0] if result["items"] else {}
    selected = {side: [{**seat, "identity": identify_seat(seat["name"])}
                       for seat in seats.get(side, []) if seat["reason"] == reason]
                for side in ("buy", "sell")}
    hot_money = [seat for side in ("buy", "sell") for seat in selected[side]
                 if seat["identity"] and seat.get("category") == "公开营业部席位"]
    return dict(source=result["source"], updated_at=result["updated_at"], error=result["error"],
                hot_money=hot_money, **selected)


def _breadth():
    rows = _get("https://push2.eastmoney.com/api/qt/ulist.np/get",
                secids="1.000001,0.399001", fields="f12,f14,f104,f105,f106,f124")["data"]["diff"]
    if {r["f12"] for r in rows} != {"000001", "399001"} or len(rows) != 2:
        raise ValueError("missing index")
    return [dict(name=r["f14"], up=int(r["f104"]), down=int(r["f105"]), flat=int(r["f106"]),
                 published=_time(r["f124"])) for r in rows]


def _flows():
    rows = _get("https://push2.eastmoney.com/api/qt/clist/get", pn=1, pz=10, po=1, np=1,
                fltt=2, fid="f62", fs="m:90+t:2", fields="f12,f14,f3,f62,f124")["data"]["diff"]
    return [dict(name=r["f14"], net=round(float(r["f62"]) / 1e8, 2), published=_time(r["f124"]))
            for r in rows if r.get("f62") not in ("-", None)]


def _indices():
    response = requests.get("https://qt.gtimg.cn/q=sh000001,sz399001,sz399006,sh000688,hkHSI,usDJI,usIXIC",
                            timeout=6)
    response.raise_for_status()
    indices = []
    groups = {"sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指",
              "sh000688": "科创50", "hkHSI": "恒生指数", "usDJI": "道琼斯", "usIXIC": "纳斯达克"}
    for raw in response.content.decode("gbk", errors="ignore").splitlines():
        fields = raw.split('="', 1)[-1].split("~")
        symbol = raw.split("=", 1)[0].removeprefix("v_")
        try:
            value, previous = float(fields[3]), float(fields[4])
            if value <= 0:
                continue
            change = (value - previous) / previous * 100 if previous else 0
            stamp = fields[30].replace("/", "-")[:10]
            if re.fullmatch(r"\d{10}", stamp):
                stamp = datetime.strptime(fields[30][:8], "%Y%m%d").date().isoformat()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", stamp):
                stamp = datetime.now(CN).date().isoformat()
            indices.append(dict(name=groups.get(symbol, fields[1]), value=value,
                                change_pct=round(change, 2), date=stamp))
        except (IndexError, TypeError, ValueError):
            continue
    for symbol, name in (("^KS11", "韩国综合"), ("^N225", "日经225")):
        try:
            chart = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/" + symbol,
                                 params={"range": "1d", "interval": "1d"}, timeout=5).json()
            meta = chart["chart"]["result"][0]["meta"]
            value, previous = float(meta["regularMarketPrice"]), float(meta["previousClose"])
            indices.append(dict(name=name, value=value,
                                change_pct=round((value - previous) / previous * 100, 2),
                                date=datetime.now(CN).date().isoformat()))
        except (requests.RequestException, KeyError, IndexError, TypeError, ValueError):
            continue
    return indices


def _quotes():
    from .screen_data import fetch_quotes
    return fetch_quotes()


FEEDS = {
    "indices": ("腾讯指数", 120, _indices),
    "quotes": ("新浪 A 股行情", 300, _quotes),
    "news": ("新浪财经滚动资讯", 90, _news),
    "research": ("东方财富个股研报", 900, _research),
    "lhb": ("东方财富龙虎榜", 1800, _lhb),
    "breadth": ("东方财富 · 上证指数及深证成指", 120, _breadth),
    "flows": ("东方财富 · 行业主力净流入", 120, _flows),
}
_locks = {key: Lock() for key in FEEDS}


def feed(key, force=False, cached_only=False):
    source, ttl, fetch = FEEDS[key]
    return cached_feed(key, source, ttl, fetch, _locks[key], force, cached_only)


def cached_feed(key, source, ttl, fetch, lock, force=False, cached_only=False):
    path = CACHE / f"{key}.json"
    empty = dict(source=source, items=[], updated_at="", error="")

    def read_cache():
        try:
            with path.open(encoding="utf8") as file:
                cached = json.load(file)
                modified = path.stat().st_mtime
            if cached["items"] and cached["updated_at"]:
                return cached, modified
        except (OSError, KeyError, ValueError, TypeError):
            pass
        return empty, 0

    if cached_only:
        return read_cache()[0]
    with lock:
        result, modified = read_cache()
        if not force and time.time() - modified < ttl:
            return result
        try:
            rows = fetch()
            if not rows:
                raise ValueError("empty feed")
        except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
            logging.warning("%s refresh failed", key)
            result["error"] = "刷新失败，显示上次成功数据" if result["items"] else "数据源暂不可用"
            return result
        result.update(items=rows, updated_at=_time(time.time()), error="")
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
            temp.replace(path)
        except OSError:
            logging.warning("Cannot save %s cache", key)
        return result


def premarket(scan, force=False):
    keys = ["breadth", "flows", "news", "lhb", "research"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        feeds = dict(zip(keys, pool.map(lambda key: feed(key, force), keys)))
    if feeds["breadth"]["error"]:
        quotes = feed("quotes")
        changes = [float(row["changepercent"] or 0) for row in quotes["items"] if row.get("volume")]
        if changes and not quotes["error"]:
            feeds["breadth"] = {**quotes, "items": [dict(name="A股", published=quotes["updated_at"],
                up=sum(v > 0 for v in changes), down=sum(v < 0 for v in changes), flat=changes.count(0))]}
    rows = feeds["breadth"]["items"]
    up = sum(row["up"] for row in rows)
    down = sum(row["down"] for row in rows)
    tone = "等待行情"
    if not feeds["breadth"]["error"] and up + down and len({r["published"][:10] for r in rows}) == 1:
        tone = "上涨居多" if up > down * 1.35 else "下跌居多" if down > up * 1.35 else "涨跌接近"
    board = feeds["lhb"]["items"]
    latest_date = board[0]["date"] if board else ""
    latest = {row["code"] for row in board if row["date"] == latest_date}
    hits = scan["items"][:8]
    strongest = sorted(feeds["flows"]["items"], key=lambda row: row["net"], reverse=True)[:3]
    return dict(tone=tone, up=up, down=down, breadth=feeds["breadth"], flows=feeds["flows"],
                date=datetime.now(CN).strftime("%Y-%m-%d"), focus_sectors=strongest,
                checklist=["开盘前核对涨跌家数和指数状态", "对照行业主力净流入与龙虎榜净买入",
                           "策略命中需结合竞价成交额和板块联动确认", "新闻与研报只作信息线索，先核验原文"],
                risks=["龙虎榜通常在收盘后披露，盘前不能当作实时资金流",
                       "公开接口可能延迟或限流", "单一新闻、研报或策略信号不构成交易依据"],
                research={**feeds["research"], "items": feeds["research"]["items"][:6]},
                news={**feeds["news"], "items": feeds["news"]["items"][:6]},
                lhb={**feeds["lhb"], "items": sorted(
                    [r for r in board if r["date"] == latest_date],
                    key=lambda r: abs(r["net"]), reverse=True)[:6]},
                strategy_hits=hits, scan_date=scan["trade_date"], scan_status=scan["error"] or scan["progress"],
                overlap=sorted({hit["name"] for hit in hits if hit["code"] in latest}),
                market={"source": feeds["breadth"]["source"],
                        "breadth": {"up": up, "down": down, "flat": sum(r["flat"] for r in rows)}})
