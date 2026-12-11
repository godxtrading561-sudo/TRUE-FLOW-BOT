import asyncio
import io
import json
import logging
import os
import random
import signal
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle
from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.request import HTTPXRequest

try:
    import yfinance as yf
except Exception:
    yf = None

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("autosignal_bot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("bot_state.json")

BOT_TOKEN = (
    os.getenv("AUTO_SIGNAL_BOT_TOKEN", "").strip()
    or os.getenv("BOT_TOKEN", "").strip()
)
CHANNEL_ID = (
    os.getenv("AUTO_SIGNAL_CHANNEL_ID", "").strip()
    or os.getenv("CHANNEL_ID", "").strip()
)

ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "0").strip() or "0"
OTC_API_KEY = os.getenv("OTC_API_KEY", "").strip()
BITCHART_BASE_URL = "https://bitchart.com"

MIN_PAYOUT = 80
OTC_DATA_EXHAUSTED = False

PAIRS = [
    ("EUR/USD", 88, 1.08450, 0.00010, "EURUSD=X", True),
    ("GBP/USD", 87, 1.26320, 0.00010, "GBPUSD=X", True),
    ("USD/JPY", 86, 154.650, 0.01000, "JPY=X", True),
    ("USD/CHF", 85, 0.88420, 0.00010, "CHF=X", True),
    ("AUD/USD", 84, 0.65480, 0.00010, "AUDUSD=X", True),
    ("USD/CAD", 84, 1.36840, 0.00010, "CAD=X", True),
    ("EUR/JPY", 86, 167.250, 0.01000, "EURJPY=X", True),
    ("GBP/JPY", 85, 195.420, 0.01000, "GBPJPY=X", True),
    ("EUR/GBP", 83, 0.85840, 0.00010, "EURGBP=X", True),
    ("AUD/JPY", 83, 101.240, 0.01000, "AUDJPY=X", True),
    ("EUR/USD (OTC)", 91, 1.08450, 0.00010, "EURUSD=X", False),
    ("GBP/USD (OTC)", 90, 1.26320, 0.00010, "GBPUSD=X", False),
    ("USD/JPY (OTC)", 89, 154.650, 0.01000, "JPY=X", False),
    ("USD/CHF (OTC)", 88, 0.88420, 0.00010, "CHF=X", False),
    ("AUD/USD (OTC)", 87, 0.65480, 0.00010, "AUDUSD=X", False),
    ("USD/CAD (OTC)", 87, 1.36840, 0.00010, "CAD=X", False),
    ("EUR/JPY (OTC)", 89, 167.250, 0.01000, "EURJPY=X", False),
    ("GBP/JPY (OTC)", 88, 195.420, 0.01000, "GBPJPY=X", False),
    ("AUD/CHF (OTC)", 86, 0.57920, 0.00010, "AUDCHF=X", False),
    ("EUR/AUD (OTC)", 86, 1.65420, 0.00010, "EURAUD=X", False),
]

ACTIVE_PAIRS = [p for p in PAIRS if p[1] >= MIN_PAYOUT]
PAIR_MAP = {p[0]: p for p in PAIRS}


def ticker_it(s: str) -> str:
    out = []
    for ch in str(s):
        code = ord(ch)
        if 65 <= code <= 90:
            out.append(chr(0x1D5D4 + (code - 65)))
        elif 97 <= code <= 122:
            out.append(chr(0x1D5EE + (code - 97)))
        elif 48 <= code <= 57:
            out.append(chr(0x1D7EC + (code - 48)))
        else:
            out.append(ch)
    return "".join(out)


def to_bitchart_symbol(pair: str) -> str:
    clean = pair.replace(" (OTC)", "").replace("/", "").replace("=", "").upper()
    return f"FX:{clean}"


def stitch_candles_clean(
    raw: list[tuple[float, float, float, float]],
    scale: float,
) -> list[tuple[float, float, float, float]]:
    if not raw:
        return []
    out = [raw[0]]
    for idx in range(1, len(raw)):
        prev_c = out[-1][3]
        _, h, l, c = raw[idx]
        o = prev_c
        high_p = max(h, o, c)
        low_p = min(l, o, c)
        if high_p == low_p:
            high_p += scale * 0.1
        out.append((o, high_p, low_p, c))
    return out


def fetch_otc_candles_raw(pair: str, scale: float, count: int = 35):
    global OTC_DATA_EXHAUSTED
    if not OTC_API_KEY or OTC_DATA_EXHAUSTED:
        return None, None
    symbol = to_bitchart_symbol(pair)
    venue = "OTC" if "(OTC)" in pair else "QUOTEX"
    query = urllib.parse.urlencode(
        {
            "symbol": symbol,
            "venue": venue,
            "tf": "1m",
            "limit": max(count, 35),
        }
    )
    url = f"{BITCHART_BASE_URL}/v1/candles?{query}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {OTC_API_KEY}",
            "Accept": "application/json",
            "User-Agent": "TrueFlowAutoBot/2.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        rows = payload.get("candles") or []
        out = []
        for item in rows[-count:]:
            o = float(item["open"])
            h = float(item["high"])
            l = float(item["low"])
            c = float(item["close"])
            if h >= max(o, c) and l <= min(o, c):
                out.append((o, h, l, c))
        if len(out) >= 18:
            return stitch_candles_clean(out, scale), f"BITCHART ({symbol})"
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 402, 403, 429):
            OTC_DATA_EXHAUSTED = True
        logger.debug("Bitchart fetch error for %s: %s", symbol, exc)
    except Exception as exc:
        logger.debug("Bitchart fetch error for %s: %s", symbol, exc)
    return None, None


def candidate_tickers(pair: str, primary_ticker: str) -> list[str]:
    clean = pair.replace(" (OTC)", "").replace("/", "").upper()
    cands = [primary_ticker]
    if clean == "USDJPY":
        cands.extend(["USDJPY=X", "JPY=X"])
    elif clean == "USDCHF":
        cands.extend(["USDCHF=X", "CHF=X"])
    elif clean == "USDCAD":
        cands.extend(["USDCAD=X", "CAD=X"])
    else:
        cands.append(f"{clean}=X")
    seen = []
    for item in cands:
        if item and item not in seen:
            seen.append(item)
    return seen


def fetch_yf_candles(pair: str, primary_ticker: str, scale: float, count: int = 35):
    if yf is None:
        return None, None
    for ticker in candidate_tickers(pair, primary_ticker):
        try:
            df = yf.download(
                tickers=ticker,
                period="1d",
                interval="1m",
                progress=False,
                auto_adjust=False,
                threads=False,
            )
            if df is None or df.empty:
                continue
            if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
                df.columns = df.columns.get_level_values(0)
            if not set(["Open", "High", "Low", "Close"]).issubset(df.columns):
                continue
            df = df.dropna(subset=["Open", "High", "Low", "Close"])
            if len(df) < 18:
                continue
            raw = []
            for _, row in df.tail(count).iterrows():
                o, h, l, c = float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"])
                if h >= max(o, c) and l <= min(o, c):
                    raw.append((o, h, l, c))
            if len(raw) >= 18:
                return stitch_candles_clean(raw, scale), ticker
        except Exception:
            continue
    return None, None


def get_live_candles(pair: str, count: int = 35, require_real_live: bool = True):
    _, _, _, scale, ticker, _ = PAIR_MAP[pair]
    if "(OTC)" in pair:
        otc_real, otc_src = fetch_otc_candles_raw(pair, scale, count)
        if otc_real:
            return otc_real, otc_src
    yf_real, yf_src = fetch_yf_candles(pair, ticker, scale, count)
    if yf_real:
        return yf_real, f"LIVE ({yf_src})"
    if require_real_live:
        return None, None
    return None, None


def ema_values(vals: list[float], period: int) -> list[float]:
    if not vals:
        return []
    k = 2.0 / (period + 1.0)
    out = [vals[0]]
    for val in vals[1:]:
        out.append(val * k + out[-1] * (1.0 - k))
    return out


def rsi_values(closes: list[float], period: int = 14) -> list[float]:
    if len(closes) < 2:
        return [50.0] * len(closes)
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]
    out = [50.0]
    for i in range(len(deltas)):
        start = max(0, i - period + 1)
        avg_g = sum(gains[start : i + 1]) / (i - start + 1)
        avg_l = sum(losses[start : i + 1]) / (i - start + 1)
        if avg_l == 0:
            rsi = 100.0 if avg_g > 0 else 50.0
        else:
            rs = avg_g / avg_l
            rsi = 100.0 - (100.0 / (1.0 + rs))
        out.append(rsi)
    return out


def evaluate_high_confluence_direction(
    candles: list[tuple[float, float, float, float]],
    scale: float,
) -> Optional[str]:
    if len(candles) < 20:
        return None

    closes = [c[3] for c in candles]
    ema_9 = ema_values(closes, 9)
    ema_21 = ema_values(closes, 21)
    ema_50 = ema_values(closes, 50)
    rsi_val = rsi_values(closes, 14)

    last_o, last_h, last_l, last_c = candles[-1]
    prev_o, prev_h, prev_l, prev_c = candles[-2]
    prev2_o, _, _, prev2_c = candles[-3]

    candle_range = max(last_h - last_l, scale * 0.05)
    body_size = abs(last_c - last_o)
    body_ratio = body_size / candle_range

    # Chop / tiny body / extreme spike filter
    if body_ratio < 0.35 or candle_range < scale * 0.25 or candle_range > scale * 4.5:
        return None

    # Strict trend alignment check (blocks counter-trend trades)
    uptrend = ema_9[-1] > ema_21[-1] > ema_50[-1] and ema_9[-1] > ema_9[-4]
    downtrend = ema_9[-1] < ema_21[-1] < ema_50[-1] and ema_9[-1] < ema_9[-4]

    if uptrend and 48.0 <= rsi_val[-1] <= 66.0:
        bull_confirm = last_c > last_o and last_c > max(prev_o, prev_c)
        pullback_seen = (prev_c < prev_o or prev2_c < prev2_o) and last_l <= ema_9[-1] * 1.0005
        if bull_confirm and (pullback_seen or last_c > prev_h):
            return "CALL"

    if downtrend and 34.0 <= rsi_val[-1] <= 52.0:
        bear_confirm = last_c < last_o and last_c < min(prev_o, prev_c)
        pullback_seen = (prev_c > prev_o or prev2_c > prev2_o) and last_h >= ema_9[-1] * 0.9995
        if bear_confirm and (pullback_seen or last_c < prev_l):
            return "PUT"

    return None


def make_chart(
    pair: str,
    direction: str,
    payout: int,
    entry_time_str: str,
    candles: list[tuple[float, float, float, float]],
    scale: float,
    status: str = "SIGNAL",
    target_idx: int = -1,
) -> bytes:
    bg_color = "#08090c"
    fig = plt.figure(figsize=(10.0, 5.2), dpi=160, facecolor=bg_color)
    gs = fig.add_gridspec(2, 1, height_ratios=[4.3, 1.15], hspace=0.06)
    ax = fig.add_subplot(gs[0], facecolor=bg_color)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg_color)

    clean_pair = pair.replace(" (OTC)", "").replace("/", "")
    title_label = f"{clean_pair} (OTC)" if "(OTC)" in pair else clean_pair
    ax.text(0.015, 0.955, title_label, transform=ax.transAxes, color="#f1f5f9", fontsize=12, fontweight="bold", va="top")

    dir_text = "BUY" if direction == "CALL" else "SELL"
    ax.text(
        0.015,
        0.885,
        f"{title_label} | M1 | {dir_text} | {payout}% Payout | {entry_time_str} UTC+5:30",
        transform=ax.transAxes,
        color="#94a3b8",
        fontsize=8.2,
        va="top",
    )

    badge_map = {
        "SIGNAL": ("LIVE SETUP", "#1d4ed8"),
        "WON": ("WIN", "#15803d"),
        "LOST": ("LOSS", "#b91c1c"),
    }
    badge_txt, badge_col = badge_map.get(status, ("SIGNAL", "#1d4ed8"))
    badge = FancyBboxPatch(
        (0.845, 0.89),
        0.135,
        0.075,
        boxstyle="round,pad=0.008,rounding_size=0.018",
        facecolor=badge_col,
        edgecolor="none",
        transform=ax.transAxes,
    )
    ax.add_patch(badge)
    ax.text(0.9125, 0.9275, badge_txt, transform=ax.transAxes, color="#ffffff", fontsize=9, fontweight="bold", ha="center", va="center")

    n = len(candles)
    xs = list(range(n))
    closes = [c[3] for c in candles]
    ax.plot(xs, ema_values(closes, 9), color="#f59e0b", linewidth=1.25, alpha=0.9)
    ax.plot(xs, ema_values(closes, 21), color="#38bdf8", linewidth=1.25, alpha=0.9)

    all_h = [c[1] for c in candles]
    all_l = [c[2] for c in candles]
    y_min, y_max = min(all_l), max(all_h)
    pad = max((y_max - y_min) * 0.16, scale * 0.5)
    ax.set_ylim(y_min - pad, y_max + pad)
    ax.set_xlim(-0.8, n + 0.8)

    for idx, (o, h, l, c) in enumerate(candles):
        col = "#16a34a" if c >= o else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.15, zorder=2)
        ax.add_patch(Rectangle((idx - 0.30, min(o, c)), 0.60, max(abs(c - o), scale * 0.04), facecolor=col, edgecolor=col, zorder=3))

    hi_idx = target_idx if target_idx >= 0 else n - 1
    if 0 <= hi_idx < n:
        ho, hh, hl, hc = candles[hi_idx]
        box_low = min(ho, hc, hl) - pad * 0.10
        box_h = max(hh - hl, scale * 0.4) + pad * 0.20
        box_col = "#22c55e" if status == "WON" else ("#ef4444" if status == "LOST" else "#38bdf8")
        ax.add_patch(Rectangle((hi_idx - 0.42, box_low), 0.84, box_h, facecolor="none", edgecolor=box_col, linewidth=1.5, zorder=5))

    ax.grid(True, color="#1e293b", linestyle="--", linewidth=0.5, alpha=0.45)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors="#94a3b8", labelsize=7.5, length=0)
    ax.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
    for spine in ax.spines.values():
        spine.set_visible(False)

    rsi_vals = rsi_values(closes, 14)
    rsi_cols = ["#16a34a" if r >= 50 else "#ef4444" for r in rsi_vals]
    ax_rsi.bar(xs, rsi_vals, color=rsi_cols, width=0.62, alpha=0.88)
    ax_rsi.set_ylim(0, 100)
    ax_rsi.set_xlim(-0.8, n + 0.8)
    ax_rsi.axhline(50, color="#334155", linewidth=0.7, linestyle=":")
    ax_rsi.tick_params(axis="y", which="both", left=False, right=False, labelleft=False, labelright=False)

    base_dt = datetime.strptime(entry_time_str, "%H:%M")
    tick_locs = list(range(0, n, 3))
    tick_labels = [(base_dt - timedelta(minutes=(n - 1 - i))).strftime("%H:%M") for i in tick_locs]
    ax_rsi.set_xticks(tick_locs)
    ax_rsi.set_xticklabels(tick_labels, color="#94a3b8", fontsize=7.5)
    for spine in ax_rsi.spines.values():
        spine.set_visible(False)

    fig.text(0.86, 0.018, f"RSI {int(round(rsi_vals[-1]))}\nTRUE FLOW BOT | 1M CHART", color="#94a3b8", fontsize=7.2)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def fmt_signal_text(pair: str, direction: str, entry_time_str: str, payout: int) -> str:
    dir_icon = "🟢 BUY (CALL)" if direction == "CALL" else "🔴 SELL (PUT)"
    return (
        f"⚡ <b>{ticker_it('TRUE FLOW AUTO SIGNAL')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 <b>Pair:</b> <code>{pair}</code>\n"
        f"⏱ <b>Timeframe:</b> 1 Minute (M1)\n"
        f"🕒 <b>Entry Time:</b> <code>{entry_time_str} IST</code>\n"
        f"📊 <b>Direction:</b> {dir_icon}\n"
        f"💰 <b>Payout:</b> {payout}%+\n"
        f"🛡 <b>Rule:</b> Non-Martingale / Max 1-Step MOS\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ <i>Strict trend &amp; payout (&gt;=80%) filtered setup.</i>"
    )


def fmt_result_text(pair: str, direction: str, entry_time_str: str, status: str) -> str:
    res_line = "✅ <b>RESULT: WIN (PROFIT)</b>" if status == "WON" else "❌ <b>RESULT: LOSS</b>"
    return (
        f"📌 <b>{ticker_it('TRADE RESULT UPDATE')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 <b>Pair:</b> <code>{pair}</code>\n"
        f"🕒 <b>Candle Time:</b> <code>{entry_time_str} IST</code>\n"
        f"📊 <b>Direction:</b> {'BUY' if direction == 'CALL' else 'SELL'}\n"
        f"{res_line}\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )


def load_state() -> dict:
    base = {
        "active": True,
        "daily_limit": 300,
        "trades_today": 0,
        "won_today": 0,
        "lost_today": 0,
        "last_pair": "",
        "date": datetime.now(IST).strftime("%Y-%m-%d"),
    }
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if data.get("date") == base["date"]:
                base.update(data)
        except Exception:
            pass
    return base


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


async def send_to_channel(bot: Bot, chat_id: str, text: str, photo: Optional[bytes] = None) -> None:
    if not chat_id:
        logger.error("AUTO_SIGNAL_CHANNEL_ID is missing")
        return
    for attempt in range(3):
        try:
            if photo:
                await bot.send_photo(chat_id=chat_id, photo=photo, caption=text, parse_mode=ParseMode.HTML)
            else:
                await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)
            return
        except TelegramError as exc:
            logger.warning("Telegram send attempt %d failed: %s", attempt + 1, exc)
            await asyncio.sleep(1.5)


async def run_loop(bot: Bot) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("Auto Signal Bot started on channel %s", CHANNEL_ID)

    while not stop_event.is_set():
        state = load_state()
        now = datetime.now(IST)
        today_str = now.strftime("%Y-%m-%d")
        if state.get("date") != today_str:
            state = load_state()
            save_state(state)

        if not state.get("active", True) or now.hour < 6 or now.hour >= 22:
            await asyncio.sleep(20)
            continue

        if state.get("trades_today", 0) >= state.get("daily_limit", 300):
            await asyncio.sleep(30)
            continue

        # Only trigger in the first 15 seconds of a candle so entry time is exact
        if now.second > 15:
            await asyncio.sleep(max(1, 60 - now.second))
            continue

        pool = [p for p in ACTIVE_PAIRS if p[0] != state.get("last_pair")]
        random.shuffle(pool)

        chosen = None
        for pair_name, payout, _, scale, _, _ in pool:
            if payout < MIN_PAYOUT:
                continue
            candles, src = await asyncio.to_thread(get_live_candles, pair_name, 35, True)
            if not candles:
                continue
            direction = evaluate_high_confluence_direction(candles, scale)
            if direction:
                chosen = (pair_name, payout, scale, candles, direction, src)
                break

        if not chosen:
            await asyncio.sleep(15)
            continue

        pair_name, payout, scale, candles, direction, src = chosen
        entry_dt = datetime.now(IST)
        entry_time_str = entry_dt.strftime("%H:%M")

        sig_chart = await asyncio.to_thread(
            make_chart,
            pair_name,
            direction,
            payout,
            entry_time_str,
            candles,
            scale,
            "SIGNAL",
            len(candles) - 1,
        )
        await send_to_channel(bot, CHANNEL_ID, fmt_signal_text(pair_name, direction, entry_time_str, payout), sig_chart)

        state["last_pair"] = pair_name
        save_state(state)

        while not stop_event.is_set():
            curr = datetime.now(IST)
            if (curr - entry_dt).total_seconds() >= 62:
                break
            await asyncio.sleep(1.0)

        if stop_event.is_set():
            break

        fresh_candles, _ = await asyncio.to_thread(get_live_candles, pair_name, 35, True)
        res_candles = fresh_candles if (fresh_candles and len(fresh_candles) >= 2) else candles
        res_o, _, _, res_c = res_candles[-1]

        won = (res_c > res_o) if direction == "CALL" else (res_c < res_o)
        status = "WON" if won else "LOST"

        res_chart = await asyncio.to_thread(
            make_chart,
            pair_name,
            direction,
            payout,
            entry_time_str,
            res_candles,
            scale,
            status,
            len(res_candles) - 1,
        )
        await send_to_channel(
            bot,
            CHANNEL_ID,
            fmt_result_text(pair_name, direction, entry_time_str, status),
            res_chart,
        )

        state = load_state()
        state["trades_today"] = int(state.get("trades_today", 0)) + 1
        if won:
            state["won_today"] = int(state.get("won_today", 0)) + 1
        else:
            state["lost_today"] = int(state.get("lost_today", 0)) + 1
        save_state(state)

        await asyncio.sleep(20)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("AUTO_SIGNAL_BOT_TOKEN / BOT_TOKEN missing")
    request = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0)
    bot = Bot(token=BOT_TOKEN, request=request)
    try:
        await run_loop(bot)
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
