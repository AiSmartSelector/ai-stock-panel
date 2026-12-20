"""Credential-free chart inputs."""

from datetime import datetime
from functools import lru_cache
from threading import Lock
from time import sleep, time

import numpy as np
import pandas as pd
import requests

from .feeds import cached_feed

_flow_lock = Lock()


def public_bars(code, date):
    return _daily(code, date, int(time() // 300))


@lru_cache(maxsize=40)
def _daily(code, date, bucket):
    exchange = "bj" if code.startswith(("4", "8", "92")) else "sh" if code.startswith("6") else "sz"
    symbol = exchange + code
    try:
        response = requests.get("https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get",
                                params={"param": f"{symbol},day,,,1000,qfq"}, timeout=8)
        response.raise_for_status()
        data = response.json()["data"][symbol]
        rows = data.get("qfqday") or data["day"]
        frame = pd.DataFrame([{ "date": row[0], "open": row[1], "close": row[2],
                                "high": row[3], "low": row[4], "volume": row[5],
                                "amount": row[8], "turnover": row[7]} for row in rows])
        for key in ("open", "close", "high", "low", "volume", "amount", "turnover"):
            frame[key] = pd.to_numeric(frame[key], errors="coerce")
        frame["volume"] *= 100
        frame["amount"] *= 10000
        frame["turnover"] /= 100
        frame.attrs["shares"] = float(data["qt"][symbol][72] or 0)
        frame.attrs["name"] = data["qt"][symbol][1]
        required = ["open", "high", "low", "close", "volume"]
        frame = frame.loc[np.isfinite(frame[required]).all(axis=1) & frame["close"].gt(0)]
        return frame.tail(1000) if len(frame) >= 2 else None
    except (ValueError, KeyError, TypeError, IndexError, requests.RequestException):
        return None


@lru_cache(maxsize=4)
def benchmark(date, bucket):
    try:
        response = requests.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                                params={"param": "sh000001,day,,,1000,qfq"}, timeout=6)
        response.raise_for_status()
        series = response.json()["data"]["sh000001"]
        rows = series.get("day") or series["qfqday"]
        return {row[0]: float(row[2]) for row in rows if float(row[2]) > 0}
    except (ValueError, KeyError, TypeError, IndexError, requests.RequestException):
        return {}


def fund_flows(code):
    def fetch():
        rows = _fetch_flows(code)
        if not rows:
            sleep(0.5)
            rows = _fetch_flows(code)
        return rows
    return cached_feed(f"fund-{code}", "东方财富个股主力净流入", 300, fetch, _flow_lock)


def _fetch_flows(code):
    market = 1 if code.startswith("6") else 0
    try:
        url = ("https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
               f"?secid={market}.{code}&lmt=120&klt=101&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56")
        response = requests.get(url, timeout=5)
        response.raise_for_status()
        data = response.json()["data"]
        if data["code"] != code:
            return []
        rows = []
        for line in data["klines"]:
            date, net, *_ = line.split(",")
            if net and net != "-" and np.isfinite(float(net)):
                rows.append(dict(date=date, net_flow=float(net)))
        return rows
    except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError):
        return []


def minute_bars(code):
    exchange = "bj" if code.startswith(("4", "8", "92")) else "sh" if code.startswith("6") else "sz"
    symbol = exchange + code
    response = requests.get("https://web.ifzq.gtimg.cn/appstock/app/minute/query",
                            params={"code": symbol}, timeout=6)
    response.raise_for_status()
    data = response.json()["data"][symbol]["data"]
    date = datetime.strptime(data["date"], "%Y%m%d").strftime("%Y-%m-%d")
    return [{"time": f"{date} {clock[:2]}:{clock[2:]}", "close": float(price)}
            for row in data["data"] for clock, price, *_ in [row.split()]]
