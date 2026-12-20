"""Local stock-screening strategies for the public panel."""

from __future__ import annotations

from datetime import datetime
from providers.feeds import CN
import numpy as np

import pandas as pd

from providers.public_data import quote_for
from providers import screen_data
from .formula import evaluate, rolling


def _batch_signals(inputs, lengths, depth):
    """Compute trailing windows once per batch. Row zero represents the latest bar."""
    close, high, volume = (inputs[key] for key in ("CLOSE", "HIGH", "VOL"))
    # Keep the same rolling mean and volume units as the original daily calculation.
    close_ma = rolling(close, 20, "mean")
    volume_ma = rolling(volume, 20, "mean")
    result = {key: np.zeros((depth, len(lengths)), dtype=bool)
              for key in ("turtle_trade", "ma_volume", "high_tight_flag", "limit_up_shakeout",
                          "uptrend_limit_down", "rps_breakout")}
    for offset in range(depth):
        end = len(close) - offset
        n = lengths - offset
        c = close[end-1]
        green = c > inputs["OPEN"][end-1]
        if end >= 12:
            prev = close[end-2]
            change = prev / close[end-3] - 1
            result["limit_up_shakeout"][offset] = ((n >= 12) & (change > .085)
                & (inputs["LOW"][end-1] < prev * .97) & green)
            result["uptrend_limit_down"][offset] = (n >= 25) & (change < -.085) & green & (c > prev)
        if end >= 22:
            peak = high[end-21:end-1].max(axis=0)
            result["turtle_trade"][offset] = (n >= 22) & (c >= peak) & green
            result["ma_volume"][offset] = ((n >= 30) & (c > close_ma[end-1])
                & (volume[end-1] > volume_ma[end-1] * 1.5))
        if end >= 50:
            prior = close[end-35:end-15].max(axis=0)
            recent = close[end-15:end]
            spread = np.ptp(recent, axis=0) / np.maximum(prior, 1)
            result["high_tight_flag"][offset] = ((n >= 50)
                & (prior > close[end-50:end-35].max(axis=0) * 1.15)
                & (spread < .12) & (c > recent.mean(axis=0)))
        if end >= 65:
            rps = (c / close[end-60] - 1) * 100
            result["rps_breakout"][offset] = (n >= 65) & (rps > 18) & (c > peak)
    return result


STRATEGIES: list[dict[str, object]] = [
    {"id": "leader_start", "name": "强势启动", "formula": "龙头启动", "group": "量化策略", "description": "13日内首次明显上涨并收在当日高位，同时成交额创阶段新高", "color": "#d93650"},
    {"id": "leader_main_rise", "name": "连续主升", "formula": "龙头主升", "group": "量化策略", "description": "连续两天明显上涨并收在高位，结合成交额和K线实体确认", "color": "#7b61c9"},
    {"id": "leader_second_wave", "name": "回踩再起", "formula": "龙头二波", "group": "量化策略", "description": "前期连续上涨后回踩均线，再次出现转强迹象", "color": "#e56b2d"},
    {"id": "dragon_acceleration", "name": "短线加速", "formula": "龙加速", "group": "量化策略", "description": "近5日涨幅较大，前日涨停、昨日未涨停，排除 ST 和当日跌停", "color": "#c94a78"},
    {"id": "leader_gene", "name": "强势形态", "formula": "龙头基因", "group": "量化策略", "description": "连续两天上涨并收在高位，信号需要足够历史数据确认", "color": "#f0a52c"},
    {"id": "trend_leader", "name": "趋势突破", "formula": "趋势龙头", "group": "量化策略", "description": "均线多头排列，价格创新高并伴随成交量放大", "color": "#4a75d1"},
    {"id": "turtle_trade", "name": "20日新高突破", "group": "量化策略", "description": "收盘价达到或超过前20个交易日高点，并且当天收阳", "color": "#287c7a"},
    {"id": "ma_volume", "name": "均线放量突破", "group": "量化策略", "description": "收盘价站上20日均线，同时成交量超过20日均量1.5倍", "color": "#546de5"},
    {"id": "high_tight_flag", "name": "高位窄幅整理", "group": "量化策略", "description": "前期上涨后横盘收敛，当前价格重新转强", "color": "#8b5cf6"},
    {"id": "limit_up_shakeout", "name": "强势回踩反弹", "group": "量化策略", "description": "前一日明显上涨，今日回踩后重新收阳", "color": "#ee7d35"},
    {"id": "uptrend_limit_down", "name": "大跌后收阳", "group": "量化策略", "description": "昨日跌幅超过8.5%，今天收阳且收盘价高于昨日", "color": "#16a085"},
    {"id": "rps_breakout", "name": "强势股再创新高", "group": "量化策略", "description": "较第60根日线收盘价上涨超过18%，并突破前20日最高价", "color": "#b14aed"},
]


def strategy_catalog() -> list[dict[str, object]]:
    return [{key: value for key, value in item.items() if key != "formula"} for item in STRATEGIES]


def scan_batch(batch, dates=None):
    if not batch:
        return
    stocks, frames = zip(*batch)
    codes = [s["code"] for s in stocks]
    names = [s["name"] for s in stocks]
    shares = np.array([s.get("shares", 0) for s in stocks])
    size = max(map(len, frames))
    inputs = {}
    for key in ("open", "close", "high", "low", "volume", "amount"):
        values = np.full((size, len(batch)), np.nan)
        for i, frame in enumerate(frames):
            if key in frame:
                values[-len(frame):, i] = frame[key].to_numpy()
        inputs["VOL" if key == "volume" else key.upper()] = values
    depth = min(len(dates) if dates else 1, size - 1)
    if depth <= 0:
        return
    lengths = np.array(list(map(len, frames)))
    eligible = np.arange(depth)[:, None] + 1 < lengths
    if dates:
        for i, frame in enumerate(frames):
            for offset, day in enumerate(frame.date.to_numpy()[:-depth-1:-1]):
                eligible[offset, i] &= str(day)[:10] in dates
    local = _batch_signals(inputs, lengths, depth)
    inputs["VOL"] /= 100  # Formula volume is in lots, FINANCE(7) is in shares.
    quotes = {}
    for strategy in STRATEGIES:
        if "formula" in strategy:
            signals = evaluate(strategy["formula"], inputs, codes, names, shares)[-depth:][::-1]
        else:
            signals = local[strategy["id"]]
        for i, offset in zip(*np.nonzero((signals & eligible).T)):
            if (i, offset) not in quotes:
                frame = frames[i]
                current = frame if not offset else frame.iloc[:-offset]
                quote = quote_for(codes[i], names[i], stocks[i]["industry"], current)
                close = current.close.to_numpy()
                rps = (close[-1] / close[-60] - 1) * 100 if len(close) >= 60 else 0
                quotes[i, offset] = {**quote, "rps": round(float(rps), 1)}
            quote = quotes[i, offset]
            yield {**quote, "strategy_id": strategy["id"], "strategy_name": strategy["name"],
                   "group": strategy["group"], "description": strategy["description"],
                   "signal": "强" if quote["change_pct"] > 3 else "中",
                   "scanned_at": datetime.now(CN).strftime("%H:%M:%S")}


def scan_stock(stock, frame):
    return list(scan_batch([(stock, frame)]))


def scan_all(progress=lambda *args: None):
    symbols, total, dates, cutoff = screen_data.refresh(progress)
    return calculate_days(screen_data.histories(symbols, dates, cutoff), dates, total, progress)


def calculate_days(histories, dates, total, progress=lambda *args: None):
    output = {date: [] for date in dates}
    counts = dict.fromkeys(dates, 0)
    batch = []
    scanned = 0

    def flush():
        for hit in scan_batch(batch, output):
            output[hit["trade_date"]].append(hit)
        batch.clear()

    progress(0, total, dates[-1], "计算最近七日")
    for stock, frame in histories:
        batch.append((stock, frame))
        for day in frame.date.to_numpy()[1:][-len(dates):]:
            if day in counts:
                counts[day] += 1
        scanned += 1
        if len(batch) == 256:
            flush()
            progress(scanned, total, dates[-1], "计算最近七日")
    if batch:
        flush()
    progress(scanned, total, dates[-1], "计算最近七日")
    if not counts[dates[-1]]:
        raise ValueError("没有可用的同日行情")
    for rows in output.values():
        rows.sort(key=lambda row: (-row["rps"], -row["change_pct"]))
    latest = output[dates[-1]]
    return {"items": latest, "count": len(latest), "universe": counts[dates[-1]],
            "history": output, "coverage": counts, "dates": dates, "total": total,
            "trade_date": dates[-1], "updated_at": datetime.now(CN).strftime("%Y-%m-%d %H:%M:%S"),
            "source": "新浪 A 股列表 · 腾讯前复权日线"}
