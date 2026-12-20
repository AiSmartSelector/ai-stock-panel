from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from time import time
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import click
import requests
from dotenv import load_dotenv
from flask import Flask, g, jsonify, render_template, request, session
from cryptography.fernet import InvalidToken
from werkzeug.security import check_password_hash, generate_password_hash

from providers.ai import DAILY_SECTIONS, AnalysisError, analyze, generate_market_content
from providers.credential_vault import vault
from providers.indicator_client import indicator_access, private_chart
from providers.quant import (NEW_TOKEN_BASE_URL, auth_header, authorize as authorize_quant,
                             require_positive_balance, text_models, verify_saved)
from providers.chart_data import benchmark, fund_flows, minute_bars, public_bars
from providers.feeds import CN, feed, lhb_seats, premarket, public_article
from providers.public_data import market_quotes, market_snapshot, quote_for, search_stocks
from providers.opening import snapshot as opening_snapshot, start as start_opening
from strategies.engine import scan_stock, strategy_catalog
from strategies.scanner import scan_recent, selection, snapshot as scan_snapshot

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
DB_PATH = Path(os.getenv("PANEL_DB_PATH") or ROOT / "data" / "panel.db")
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config.update(SESSION_COOKIE_NAME="panel_session", SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.getenv("PANEL_HTTPS") == "1")

ASSET_VERSIONS = {
    name: sha256((ROOT / "static" / name).read_bytes()).hexdigest()[:16]
    for name in ("app.css", "app.js", "stock-terminal.js")
}


@app.template_global()
def panel_asset(name):
    return f"/static/{name}?v={ASSET_VERSIONS[name]}"


@app.before_request
def ensure_opening_scheduler():
    start_opening()


def db() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("CREATE TABLE IF NOT EXISTS watchlist (code TEXT PRIMARY KEY, note TEXT DEFAULT '', created_at TEXT NOT NULL)")
    connection.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS user_preferences (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        nickname TEXT, theme TEXT, density TEXT, session_version INTEGER NOT NULL DEFAULT 0
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS user_watchlist (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        code TEXT NOT NULL, note TEXT DEFAULT '', created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, code)
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS user_newtoken (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        model TEXT NOT NULL, encrypted_key BLOB NOT NULL, verified_at REAL NOT NULL
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS daily_reports (
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL,
        report TEXT NOT NULL, PRIMARY KEY (user_id, kind)
    )""")
    connection.commit()
    return connection


def _session_key() -> str:
    with closing(db()) as connection, connection:
        connection.execute("INSERT OR IGNORE INTO settings VALUES (?, ?)", ("session_key", secrets.token_hex(32)))
        return connection.execute("SELECT value FROM settings WHERE key = 'session_key'").fetchone()["value"]


app.secret_key = os.getenv("PANEL_SECRET_KEY") or _session_key()


def _account(connection, user_id):
    return connection.execute("""
        SELECT u.id, u.username, coalesce(p.nickname, u.username) AS nickname,
               p.theme, p.density, coalesce(p.session_version, 0) AS version
        FROM users u LEFT JOIN user_preferences p ON p.user_id = u.id WHERE u.id = ?
    """, (user_id,)).fetchone()


@app.before_request
def load_account():
    g.account = None
    if "user_id" not in session or request.endpoint == "static":
        return
    with closing(db()) as connection:
        account = _account(connection, session["user_id"])
    if not account or account["version"] != session.get("session_version", 0):
        session.clear()
        return
    g.account = account


def _newtoken_profile(user_id):
    if user_id is None:
        return None
    with closing(db()) as connection:
        return connection.execute(
            "SELECT model, encrypted_key, verified_at FROM user_newtoken WHERE user_id = ?", (user_id,)
        ).fetchone()


def _saved_key(profile):
    try:
        return vault(DB_PATH).decrypt(profile["encrypted_key"]).decode("ascii")
    except (InvalidToken, OSError, ValueError):
        raise AnalysisError("无法读取已保存的 API Key，请检查服务端密钥配置或重新保存", 503) from None


def _quant_profile(user_id, *, check_balance=False):
    profile = _newtoken_profile(user_id)
    if profile is None:
        raise AnalysisError("请先配置 NewToken API Key", 403)
    key = _saved_key(profile)
    if check_balance:
        require_positive_balance(key)
    if not 0 <= time() - profile["verified_at"] < 300:
        try:
            verify_saved(profile["model"], key)
        except AnalysisError as exc:
            if exc.status in (401, 403):
                with closing(db()) as connection, connection:
                    connection.execute("UPDATE user_newtoken SET verified_at = 0 WHERE user_id = ? AND encrypted_key = ?",
                                       (user_id, profile["encrypted_key"]))
            raise
        with closing(db()) as connection, connection:
            updated = connection.execute(
                "UPDATE user_newtoken SET verified_at = ? WHERE user_id = ? AND encrypted_key = ? AND model = ?",
                (time(), user_id, profile["encrypted_key"], profile["model"])
            )
            if not updated.rowcount:
                raise AnalysisError("NewToken 配置已变更，请重试", 409)
    return profile["model"], key


@app.before_request
def protect_account_requests():
    quant = request.path.startswith(("/api/quant/", "/api/daily-content/"))
    protected = (quant or request.path.startswith(("/api/account/", "/api/watchlist"))
                 or (g.account and request.path == "/api/settings"))
    if protected and request.method in {"POST", "DELETE"} and request.headers.get("X-Panel-Request") != "1":
        return jsonify(error="请求来源无效，请刷新页面后重试"), 403
    expected_user = request.headers.get("X-Panel-Account")
    personal = (quant or request.path.startswith("/api/watchlist") or request.endpoint == "api_stock_indicators"
                or request.path in ("/api/account/profile", "/api/account/password", "/api/settings"))
    if personal and expected_user is not None:
        if expected_user != str(session.get("user_id", "")):
            return jsonify(error="登录账号已变化，请重新登录"), 401


@app.after_request
def prevent_account_caching(response):
    if request.path in ("/", "/api/settings") or request.path.startswith(("/api/account/", "/api/watchlist", "/api/overview", "/api/stock/", "/api/quant/", "/api/daily-content/")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/account/<action>")
def api_account(action):
    if action == "logout":
        session.clear()
        return jsonify(ok=True)
    if action not in {"register", "login"}:
        return jsonify(error="未知账号操作"), 404
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="请输入用户名和密码"), 400
    username = body.get("username")
    username = username.strip().casefold() if isinstance(username, str) else ""
    password = body.get("password")
    if not re.fullmatch(r"[\w-]{3,32}", username) or not isinstance(password, str) or not 8 <= len(password) <= 128:
        return jsonify(error="用户名需为 3–32 个字母、汉字、数字、下划线或连字符，密码需为 8–128 个字符"), 400
    with closing(db()) as connection, connection:
        # Read the password and session version together so a concurrent password
        # change also invalidates a login verified against the previous hash.
        lookup = """SELECT u.id, u.password_hash, coalesce(p.session_version,0) AS version
                    FROM users u LEFT JOIN user_preferences p ON p.user_id=u.id WHERE u.username=?"""
        existing = connection.execute(lookup, (username,)).fetchone()
        if not existing:
            inserted = connection.execute("INSERT OR IGNORE INTO users(username, password_hash) VALUES (?, ?)",
                                          (username, generate_password_hash(password)))
            if not inserted.rowcount:
                existing = connection.execute(lookup, (username,)).fetchone()
        if existing:
            if action == "register":
                return jsonify(error="用户名已存在"), 409
            if not check_password_hash(existing["password_hash"], password):
                return jsonify(error="用户名或密码错误"), 401
            account = _account(connection, existing["id"])
            if account["version"] != existing["version"]:
                return jsonify(error="密码已变更，请重新登录"), 401
        else:
            account = _account(connection, inserted.lastrowid)
    session.clear()
    session.update(user_id=account["id"], session_version=account["version"])
    return jsonify(id=account["id"], username=username, nickname=account["nickname"], created=not existing,
                   theme=account["theme"], density=account["density"])


@app.post("/api/account/profile")
def api_account_profile():
    if not g.account:
        return jsonify(error="请先登录"), 401
    body = request.get_json(silent=True)
    nickname = body.get("nickname") if isinstance(body, dict) else None
    nickname = nickname.strip() if isinstance(nickname, str) else ""
    if not 1 <= len(nickname) <= 32 or not nickname.isprintable():
        return jsonify(error="昵称需为 1–32 个可见字符"), 400
    with closing(db()) as connection, connection:
        connection.execute("""INSERT INTO user_preferences(user_id,nickname) VALUES (?,?)
            ON CONFLICT(user_id) DO UPDATE SET nickname=excluded.nickname""", (g.account["id"], nickname))
    return jsonify(nickname=nickname)


@app.post("/api/account/password")
def api_account_password():
    if not g.account:
        return jsonify(error="请先登录"), 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="请输入当前密码和新密码"), 400
    current, new = body.get("current_password"), body.get("new_password")
    if not isinstance(current, str) or not 8 <= len(current) <= 128:
        return jsonify(error="当前密码错误"), 400
    if not isinstance(new, str) or not 8 <= len(new) <= 128 or new == current:
        return jsonify(error="新密码需为 8–128 个字符，且不能与当前密码相同"), 400
    user_id = g.account["id"]
    with closing(db()) as connection, connection:
        stored = connection.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()[0]
        if not check_password_hash(stored, current):
            return jsonify(error="当前密码错误"), 400
        changed = connection.execute("UPDATE users SET password_hash=? WHERE id=? AND password_hash=?",
                                     (generate_password_hash(new), user_id, stored))
        if not changed.rowcount:
            return jsonify(error="密码已变更，请重新登录"), 409
        connection.execute("""INSERT INTO user_preferences(user_id,session_version) VALUES (?,1)
            ON CONFLICT(user_id) DO UPDATE SET session_version=session_version+1""", (user_id,))
        version = _account(connection, user_id)["version"]
    session["session_version"] = version
    return jsonify(ok=True)


@app.cli.command("import-watchlist")
@click.argument("username")
def import_watchlist(username):
    """Copy the legacy watchlist to an existing account."""
    with closing(db()) as connection, connection:
        user = connection.execute("SELECT id FROM users WHERE username = ?", (username.strip().casefold(),)).fetchone()
        if user is None:
            raise click.ClickException("请先注册该用户名")
        cursor = connection.execute(
            "INSERT OR IGNORE INTO user_watchlist(user_id, code, note, created_at) "
            "SELECT ?, code, note, created_at FROM watchlist", (user["id"],)
        )
    click.echo(f"已导入 {cursor.rowcount} 条自选")


def _watchlist(user_id, *, indicators=False, columns=None, ticket=None) -> list[dict[str, object]]:
    with closing(db()) as connection:
        rows = connection.execute(
            "SELECT code, note FROM user_watchlist WHERE user_id = ? ORDER BY created_at DESC, code", (user_id,)
        ).fetchall()
    today = datetime.now(CN).date().isoformat()

    def load(row):
        history = public_bars(row["code"], today)
        if history is None or len(history) < 2:
            return dict(code=row["code"], name=row["code"], note=row["note"], unavailable=True)
        quote = quote_for(row["code"], history.attrs["name"], "A股", history)
        if indicators:
            bars = _daily_candles(history)
            try:
                quote.update(private_chart(bars, row["code"], quote["name"], index, [],
                                           summary=True, ticket=ticket))
            except AnalysisError as exc:
                quote["indicator_error"] = str(exc)
        return {**quote, "note": row["note"]}

    index = benchmark(today, int(time() // 300)) if rows and indicators and "purple" in columns else {}
    if len(rows) < 2:
        return [load(row) for row in rows]
    with ThreadPoolExecutor(max_workers=min(len(rows), 6)) as pool:
        return list(pool.map(load, rows))


def _daily_candles(history):
    kline = []
    for row in history.itertuples():
        bar = {"time": str(row.date)[:10], "open": float(row.open), "high": float(row.high),
               "low": float(row.low), "close": float(row.close), "volume": int(row.volume)}
        for key in ("amount", "turnover"):
            value = getattr(row, key, None)
            if value is not None:
                try:
                    value = float(value)
                    if 0 <= value < float("inf"):
                        bar[key] = value
                except (ValueError, TypeError):
                    pass
        kline.append(bar)
    return kline


def _stock_detail(code: str) -> dict[str, object]:
    today = datetime.now(CN).date().isoformat()
    history = public_bars(code, today)
    if history is None or history.empty:
        return {"error": "公开行情暂时不可用，请稍后重试", "code": code}
    stock = dict(code=code, name=history.attrs["name"], industry="A股", shares=history.attrs["shares"])
    kline = _daily_candles(history)
    return {"quote": quote_for(code, stock["name"], stock["industry"], history),
            "kline": kline, "indicator_service": True,
            "source": "腾讯公开前复权日K",
            "strategies": scan_stock(stock, history),
            "news": [item for item in feed("news")["items"]
                     if stock["name"] in item["title"] or code in item["stocks"]],
            "research": [item for item in feed("research")["items"] if item["code"] == code],
            "lhb": [item for item in feed("lhb")["items"] if item["code"] == code]}


@app.get("/")
def index():
    return render_template("index.html", strategy_count=len(strategy_catalog()),
                           account=g.account)


@app.get("/healthz")
def healthz():
    return jsonify({"ok": True, "service": "public-market-panel", "time": datetime.now(CN).isoformat(timespec="seconds")})


@app.get("/api/overview")
def api_overview():
    snapshot = market_snapshot()
    scan = scan_snapshot()
    return jsonify({"snapshot": snapshot, "strategy_hits": scan["count"],
                    "strategy_updated_at": scan["updated_at"], "running": scan["running"],
                    "error": scan["error"], "news": feed("news")["items"][:4],
                    "watchlist": _watchlist(session["user_id"]) if "user_id" in session else []})


@app.get("/api/overview/quotes")
def api_overview_quotes():
    return jsonify(market_quotes(feed("quotes", cached_only=request.args.get("cached") == "1")))


@app.get("/api/overview/<part>")
def api_overview_part(part):
    if part in {"indices", "flows", "news"}:
        data = feed(part)
        if part == "news":
            data = {**data, "items": data["items"][:4]}
        return jsonify(data)
    if part == "strategies":
        scan = scan_snapshot()
        return jsonify({key: scan[key] for key in ("items", "count", "updated_at", "running", "error", "progress", "scan")})
    return jsonify(error="未知工作台数据"), 404


@app.get("/api/market")
def api_market():
    return jsonify(market_snapshot(request.args.get("refresh") == "1"))


@app.get("/api/stock/<code>")
def api_stock_detail(code: str):
    normalized = "".join(ch for ch in str(code) if ch.isdigit())[:6]
    if len(normalized) != 6:
        return jsonify({"error": "请输入 6 位股票代码"}), 400
    result = _stock_detail(normalized)
    return jsonify(result), 503 if "error" in result else 200


def _access_error(exc):
    delay = getattr(exc, "retry_after", None)
    if delay:
        return jsonify(error=str(exc), retry_after=delay), 429, {"Retry-After": str(delay)}
    return jsonify(error=str(exc)), exc.status


def _require_indicator_access():
    user_id = session.get("user_id")
    if user_id is None:
        raise AnalysisError("请登录后配置 NewToken", 401)
    model, key = _quant_profile(user_id)
    return indicator_access(model, key)


@app.get("/api/quant/indicator-access")
def api_indicator_access():
    try:
        _require_indicator_access()
        return jsonify(allowed=True)
    except AnalysisError as exc:
        return _access_error(exc)


@app.get("/api/stock/<code>/indicators")
def api_stock_indicators(code: str):
    if not re.fullmatch(r"[0-9]{6}", code):
        return jsonify(error="请输入 6 位股票代码"), 400
    try:
        ticket = _require_indicator_access()
        today = datetime.now(CN).date().isoformat()
        history = public_bars(code, today)
        if history is None or history.empty:
            return jsonify(error="日 K 行情暂不可用"), 503
        bars = _daily_candles(history)
        chart = private_chart(bars, code, history.attrs["name"],
                              benchmark(today, int(time() // 300)), fund_flows(code)["items"], ticket=ticket)
        return jsonify(**chart, kline=bars,
                       cloud_data_source="本地日 K 量价计算")
    except AnalysisError as exc:
        return _access_error(exc)


@app.get("/api/stock/<code>/minute")
def api_stock_minute(code: str):
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return jsonify({"error": "请输入 6 位股票代码"}), 400
    try:
        items = minute_bars(code)
    except (ValueError, KeyError, TypeError, IndexError, requests.RequestException):
        items = []
    return jsonify({"items": items, "source": "腾讯公开分时行情"})


@app.get("/api/strategies")
def api_strategies():
    try:
        return jsonify(selection(request.args.get("group", "all"), request.args.get("strategy_id")))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.get("/api/strategies/status")
def api_strategy_status():
    scan = scan_snapshot()
    return jsonify({key: scan[key] for key in ("running", "progress", "scan", "trade_date", "error")})


@app.get("/api/strategies/recent")
def api_strategies_recent():
    try:
        days = int(request.args.get("days", "7"))
        if not 1 <= days <= 7:
            raise ValueError
        return jsonify(scan_recent(days))
    except (ValueError, TypeError):
        return jsonify(error="天数应为 1 至 7"), 400


@app.post("/api/strategies/scan")
def api_strategy_scan():
    return jsonify(scan_snapshot(force=True)), 202


@app.get("/api/premarket")
def api_premarket():
    scan = scan_snapshot()
    result = premarket(scan, request.args.get("refresh") == "1")
    result["opening"] = opening_snapshot(scan["items"])
    return jsonify(result)


@app.get("/api/review")
def api_review():
    snapshot = market_snapshot(request.args.get("refresh") == "1")
    scan = scan_snapshot()
    sectors = sorted(snapshot["industry_flow"], key=lambda item: item["net"], reverse=True)
    breadth = snapshot["breadth"]
    up, down = breadth["up"], breadth["down"]
    tone = "等待行情" if up is None else "上涨居多" if up > down else "下跌居多" if down > up else "涨跌持平"
    sectors_text = "、".join(item["name"] for item in sectors[:3])
    summary = f"行业主力净流入排名靠前的有{sectors_text}。" if sectors_text else "暂未取得行业资金。"
    if scan["trade_date"]:
        summary += f"本地策略在 {scan['trade_date']} 命中 {scan['count']} 条信号。"
    summary += scan["error"] or scan["progress"]
    return jsonify(date=snapshot["trade_date"] or "日期待更新", market_tone=tone, breadth=breadth,
                   sectors=sectors, leaders=scan["items"][:10], summary=summary + snapshot["error"],
                   tomorrow=["观察行业资金方向是否延续", "核对策略信号的成交量变化", "查看新披露的龙虎榜和研报"])


def _daily_facts(kind):
    now = datetime.now(CN)
    with ThreadPoolExecutor(max_workers=3) as pool:
        news = pool.submit(feed, "news")
        board = pool.submit(feed, "lhb")
        research = pool.submit(feed, "research") if kind == "morning" else None
        market = market_snapshot()
    indices = market["indices"]
    trade_date = next((i["date"] for i in indices
                       if i["name"] in ("上证指数", "深证成指", "创业板指", "科创50")), "")
    if not trade_date:
        raise AnalysisError("暂未取得带日期的 A 股指数，本次未调用 AI", 503)
    cutoff = (now - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    headlines = [{"时间": n["published"], "标题": n["title"][:160]}
                 for n in news.result()["items"] if cutoff <= n.get("published", "") <= stamp][:16]
    seats = [row for row in board.result()["items"] if row["date"] == trade_date]
    seats.sort(key=lambda row: abs(row["net"]), reverse=True)
    scan = scan_snapshot()
    facts = {
        "北京时间": stamp, "A股指数日期": trade_date, "指数": indices,
        "行情更新时间": market["updated_at"], "数据提示": market["error"],
        "涨跌家数及涨跌停估算": market["breadth"], "行业主力净流入（亿元）": market["industry_flow"],
        "近24小时新闻": headlines,
        "指数同日龙虎榜（净额单位亿元）": [{k: row[k] for k in ("code", "name", "net", "reason")} for row in seats[:10]],
        "策略扫描日期": scan["trade_date"],
        "策略样本": [{k: row.get(k) for k in ("code", "name", "strategy_name", "change_pct")}
                    for row in scan["items"][:12]],
    }
    if kind == "morning":
        examples = {row["name"]: {} for row in market["industry_flow"]}
        for row in research.result()["items"]:
            group = examples.get(row.get("industry"))
            code = row.get("code")
            if (group is not None and len(group) < 2 and row.get("name")
                    and isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code)):
                group.setdefault(code, {field: row[field] for field in ("code", "name", "date", "title")})
        facts["分行业研报案例"] = {name: list(rows.values()) for name, rows in examples.items() if rows}
        opening = opening_snapshot(scan["items"])
        if opening.get("is_today"):
            facts["09:26开盘前行情"] = opening["items"][:8]
    return trade_date, facts


@app.route("/api/daily-content/<kind>", methods=["GET", "POST"])
def api_daily_content(kind):
    if kind not in DAILY_SECTIONS:
        return jsonify(error="不支持的市场简报类型"), 400
    user_id = session.get("user_id")
    if user_id is None:
        return jsonify(error="请先登录后生成 AI 简报"), 401
    if request.method in ("GET", "HEAD"):
        profile = _newtoken_profile(user_id)
        with closing(db()) as connection:
            row = connection.execute("SELECT report FROM daily_reports WHERE user_id=? AND kind=?",
                                     (user_id, kind)).fetchone()
        return jsonify(model=profile["model"] if profile else "", report=json.loads(row["report"]) if row else None)
    try:
        model, key = _quant_profile(user_id, check_balance=True)
        trade_date, facts = _daily_facts(kind)
        report = generate_market_content(kind, facts, model, auth_header(key), NEW_TOKEN_BASE_URL)
        report.update(kind=kind, model=model, trade_date=trade_date, data_notice=facts["数据提示"],
                      quote_time=facts["行情更新时间"],
                      generated_at=datetime.now(CN).strftime("%Y-%m-%d %H:%M:%S"))
        with closing(db()) as connection, connection:
            connection.execute("INSERT OR REPLACE INTO daily_reports VALUES (?, ?, ?)",
                               (user_id, kind, json.dumps(report, ensure_ascii=False)))
        return jsonify(model=model, report=report)
    except AnalysisError as exc:
        return jsonify(error=str(exc)), exc.status



@app.get("/api/news")
def api_news():
    return jsonify(feed("news", request.args.get("refresh") == "1"))


@app.post("/api/news/analyze", defaults={"kind": "news"})
@app.post("/api/research/analyze", defaults={"kind": "research"})
@app.post("/api/ai/test", defaults={"kind": "test"})
def api_analysis(kind):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="请求格式错误"), 400
    origin = request.headers.get("Origin")
    if origin and origin != request.host_url.rstrip("/"):
        return jsonify(error="仅允许当前工作台发起请求"), 403
    local = request.remote_addr in ("127.0.0.1", "::1") and request.host.split(":")[0] in ("localhost", "127.0.0.1")
    try:
        auth = request.headers.get("Authorization", "")
        if not auth and kind != "test":
            model, key = _quant_profile(session.get("user_id"))
            body = {**body, "base_url": NEW_TOKEN_BASE_URL, "model": model}
            auth = auth_header(key)
        content = analyze(kind, body, auth, allow_local=local)
        return jsonify(content=content)
    except AnalysisError as exc:
        return jsonify(error=str(exc)), exc.status


@app.get("/api/quant/models")
def api_quant_models():
    if session.get("user_id") is None:
        return jsonify(error="请先登录"), 401
    try:
        return jsonify(models=text_models())
    except AnalysisError as exc:
        return jsonify(error=str(exc)), exc.status


@app.route("/api/quant/config", methods=["GET", "POST", "DELETE"])
def api_quant_config():
    user_id = session.get("user_id")
    if user_id is None:
        return jsonify(error="请先登录"), 401
    profile = _newtoken_profile(user_id)
    if request.method == "GET":
        return jsonify(configured=profile is not None, model=profile["model"] if profile else "")
    if request.method == "DELETE":
        with closing(db()) as connection, connection:
            connection.execute("DELETE FROM user_newtoken WHERE user_id = ?", (user_id,))
        return jsonify(configured=False, model="")
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("model"), str):
        return jsonify(error="请选择 NewToken 文本模型"), 400
    model, key = body["model"], body.get("api_key", "")
    try:
        if model not in text_models():
            raise AnalysisError("请选择模型广场中的文本模型")
        if key == "" and profile is not None:
            key = _saved_key(profile)
        require_positive_balance(key)
        authorize_quant(NEW_TOKEN_BASE_URL, model, auth_header(key))
        encrypted_key = vault(DB_PATH).encrypt(key.encode("ascii"))
    except AnalysisError as exc:
        return jsonify(error=str(exc)), exc.status
    except (OSError, ValueError):
        return jsonify(error="无法加密保存 API Key，请检查服务端密钥配置"), 503
    with closing(db()) as connection, connection:
        connection.execute(
            "INSERT INTO user_newtoken VALUES (?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
            "model=excluded.model, encrypted_key=excluded.encrypted_key, verified_at=excluded.verified_at",
            (user_id, model, encrypted_key, time()),
        )
    return jsonify(configured=True, model=model)


@app.get("/api/research")
def api_research():
    return jsonify(feed("research", request.args.get("refresh") == "1"))


@app.get("/api/research/<identifier>")
def api_research_detail(identifier):
    try:
        from providers.ai import report_text
        return jsonify(content=report_text(identifier), source="东方财富公开研报")
    except AnalysisError as exc:
        return jsonify(error=str(exc)), exc.status


@app.get("/api/news/detail")
def api_news_detail():
    try:
        return jsonify(content=public_article(request.args.get("url", "")), source="新浪公开资讯")
    except (requests.RequestException, ValueError, TypeError):
        return jsonify(error="暂时无法读取这条公开新闻正文"), 502


@app.get("/api/lhb")
def api_lhb():
    return jsonify(feed("lhb", request.args.get("refresh") == "1"))


@app.get("/api/lhb/<code>/seats")
def api_lhb_seats(code):
    day = request.args.get("date", "")
    reason = request.args.get("reason", "").strip()
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return jsonify(error="请输入 6 位股票代码"), 400
    try:
        if datetime.fromisoformat(day).date().isoformat() != day:
            raise ValueError
    except ValueError:
        return jsonify(error="上榜日期格式应为 YYYY-MM-DD"), 400
    if not reason or len(reason) > 300:
        return jsonify(error="请输入有效的上榜原因"), 400
    result = lhb_seats(code, day, reason)
    return jsonify(result), 503 if result["error"] and not result["updated_at"] else 200


@app.get("/api/watchlist/search")
def api_watchlist_search():
    if session.get("user_id") is None:
        return jsonify(error="请先登录后管理自选"), 401
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify(items=[])
    rows = feed("quotes", cached_only=True)["items"] or feed("quotes")["items"]
    if not rows:
        return jsonify(error="股票列表暂不可用，可直接输入六位代码添加"), 503
    return jsonify(items=search_stocks(rows, query[:32]))


@app.route("/api/watchlist", methods=["GET", "POST"])
def api_watchlist():
    user_id = session.get("user_id")
    if user_id is None:
        return jsonify(error="请先登录后管理自选"), 401
    if request.method == "POST":
        body = request.get_json(silent=True)
        code = str(body.get("code", "")).strip() if isinstance(body, dict) else ""
        if not re.fullmatch(r"[0-9]{6}", code):
            return jsonify({"error": "请输入 6 位股票代码"}), 400
        note = str(body.get("note", ""))[:120]
        with closing(db()) as connection, connection:
            connection.execute(
                "INSERT INTO user_watchlist(user_id, code, note, created_at) VALUES (?,?,?,?) "
                "ON CONFLICT(user_id, code) DO UPDATE SET note=excluded.note WHERE ?",
                (user_id, code, note, datetime.now(CN).isoformat(timespec="seconds"), "note" in body)
            )
        return jsonify(ok=True)
    columns = set(request.args.get("columns", "").split(",")) & {
        "purple", "gs", "dark_pool", "research", "main_buy", "valuation", "swing"}
    error = ""
    allowed = False
    ticket = None
    if columns:
        with closing(db()) as connection:
            has_stocks = connection.execute("SELECT 1 FROM user_watchlist WHERE user_id=? LIMIT 1", (user_id,)).fetchone()
        if has_stocks:
            try:
                ticket = _require_indicator_access()
                allowed = True
            except AnalysisError as exc:
                error = str(exc)
    items = _watchlist(user_id, indicators=allowed, columns=columns, ticket=ticket)
    return jsonify(items=items, indicator_error=error or next(
        (item["indicator_error"] for item in items if item.get("indicator_error")), ""))


@app.delete("/api/watchlist/<code>")
def api_watchlist_delete(code: str):
    user_id = session.get("user_id")
    if user_id is None:
        return jsonify(error="请先登录后管理自选"), 401
    with closing(db()) as connection, connection:
        connection.execute("DELETE FROM user_watchlist WHERE user_id = ? AND code = ?", (user_id, code))
    return jsonify(ok=True)


@app.get("/api/settings")
def api_settings():
    if g.account:
        return jsonify(theme=g.account["theme"] or "royal", density=g.account["density"] or "comfortable")
    with closing(db()) as connection, connection:
        rows = connection.execute(
            "SELECT key, value FROM settings WHERE key IN ('theme', 'density')"
        ).fetchall()
    values = {row["key"]: row["value"] for row in rows}
    values.setdefault("theme", "royal")
    values.setdefault("density", "comfortable")
    return jsonify(values)


@app.post("/api/settings")
def api_settings_save():
    body = request.get_json(silent=True) or {}
    allowed = {"theme": ("royal", "red", "purple", "teal", "orange", "gold"), "density": ("comfortable", "compact")}
    if not isinstance(body, dict) or any(k in body and body[k] not in options for k, options in allowed.items()):
        return jsonify(error="请选择有效的主题和页面密度"), 400
    with closing(db()) as connection, connection:
        if g.account:
            connection.execute("""INSERT INTO user_preferences(user_id,theme,density) VALUES (?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET theme=coalesce(excluded.theme,theme),
                density=coalesce(excluded.density,density)""",
                (g.account["id"], body.get("theme"), body.get("density")))
            g.account = _account(connection, g.account["id"])
            return api_settings()
        for key in allowed:
            if key in body:
                connection.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (key, str(body[key])[:40]))
    return api_settings()


if __name__ == "__main__":
    start_opening()
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5050")), debug=False)
