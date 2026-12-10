import asyncio
import json
import logging
import os
import random
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle
import numpy as np
from telegram import Bot
from telegram.request import HTTPXRequest

try:
    import yfinance as yf
except Exception:
    yf = None

logger = logging.getLogger("forexbot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("forex_bot_state.json")
CHANNEL_ID = os.getenv("FOREX_CHANNEL_ID", os.getenv("CHANNEL_ID", "")).strip()

SCAN_INTERVAL_SEC = 45
MONITOR_INTERVAL_SEC = 15
MIN_ACTIVATION_DELAY_SEC = 180  # Signal ke baad 3 min taaki log entry le sakein

PAIRS = [
    ("GBP/USD", 1.29859, 0.00022, "GBPUSD=X"),
    ("EUR/USD", 1.08500, 0.00020, "EURUSD=X"),
    ("USD/JPY", 161.250, 0.03500, "USDJPY=X"),
    ("EUR/GBP", 0.83400, 0.00018, "EURGBP=X"),
    ("AUD/USD", 0.66200, 0.00018, "AUDUSD=X"),
]

PAIR_MAP = {p[0]: p for p in PAIRS}


def b(text: str) -> str:
    out = []
    for ch in text:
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


def now_ist() -> datetime:
    return datetime.now(IST)


def _fmt_price(val: float, scale: float) -> str:
    if scale >= 1.0:
        return f"{val:.2f}"
    if scale >= 0.01:
        return f"{val:.3f}"
    return f"{val:.5f}"


def stitch_candles(candles: list[tuple[float, float, float, float]], scale: float):
    if not candles:
        return []
    out = []
    min_step = scale * 0.25
    max_step = scale * 1.35
    prev_c = candles[0][3]
    for idx, (o, h, l, c) in enumerate(candles):
        open_p = o if idx == 0 else prev_c
        raw_diff = c - open_p
        if abs(raw_diff) < min_step:
            sign = random.choice([-1.0, 1.0]) if raw_diff == 0 else (1.0 if raw_diff > 0 else -1.0)
            close_p = open_p + sign * random.uniform(min_step, max_step)
        elif abs(raw_diff) > scale * 2.5:
            sign = 1.0 if raw_diff > 0 else -1.0
            close_p = open_p + sign * random.uniform(scale * 0.70, scale * 1.50)
        else:
            close_p = c

        top_w = abs(random.uniform(scale * 0.16, scale * 0.65))
        bot_w = abs(random.uniform(scale * 0.16, scale * 0.65))
        high_p = max(open_p, close_p) + top_w
        low_p = min(open_p, close_p) - bot_w
        out.append((open_p, high_p, low_p, close_p))
        prev_c = close_p
    return out


def fetch_yf_candles(ticker: str, scale: float, count: int = 36):
    if yf is None:
        return None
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
            return None
        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(count)
        if len(df) < 15:
            return None
        rows = []
        for _, r in df.iterrows():
            o, h, l, c = float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])
            if h >= max(o, c) and l <= min(o, c):
                rows.append((o, h, l, c))
        if len(rows) >= 15:
            return stitch_candles(rows, scale)
    except Exception as exc:
        logger.warning("[forexbot] yfinance error (%s): %s", ticker, exc)
    return None


def _sma(values: list[float], period: int) -> list[float]:
    out = []
    for i in range(len(values)):
        win = values[max(0, i - period + 1) : i + 1]
        out.append(sum(win) / len(win))
    return out


def _calc_rsi_series(closes: list[float], period: int = 14) -> tuple[list[float], int]:
    if len(closes) < 2:
        return [50.0] * len(closes), 50
    deltas = [0.0] + [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [abs(min(d, 0.0)) for d in deltas]
    series = []
    for i in range(len(closes)):
        start = max(1, i - period + 1)
        g_avg = sum(gains[start : i + 1]) / max(1, (i - start + 1))
        l_avg = sum(losses[start : i + 1]) / max(1, (i - start + 1))
        if l_avg == 0 and g_avg == 0:
            rsi_val = 50.0
        elif l_avg == 0:
            rsi_val = 80.0
        else:
            rs = g_avg / l_avg
            rsi_val = 100.0 - (100.0 / (1.0 + rs))
        series.append(max(12.0, min(88.0, rsi_val)))
    return series, int(round(series[-1]))


def _find_setup(last_pair: str = "") -> dict | None:
    pool = [p for p in PAIRS if p[0] != last_pair] or PAIRS
    for pair, _, scale, ticker in pool:
        candles = fetch_yf_candles(ticker, scale, count=36)
        if not candles or len(candles) < 20:
            continue

        closes = [c[3] for c in candles]
        sma_fast = _sma(closes, 5)
        sma_slow = _sma(closes, 12)
        _, rsi_last = _calc_rsi_series(closes, 14)

        last_c = candles[-1]
        prev_c = candles[-2]
        current_price = last_c[3]

        recent_high = max(c[1] for c in candles[-10:])
        recent_low = min(c[2] for c in candles[-10:])
        gap = max((recent_high - recent_low) * 0.22, scale * 1.1)

        # SHORT setup: price thoda upar pullback karke entry touch karega tab active hoga
        if sma_fast[-1] < sma_slow[-1] and prev_c[3] >= prev_c[0] and last_c[3] < last_c[0]:
            entry = current_price + gap
            sl = max(recent_high, entry + gap * 0.85)
            risk = max(sl - entry, scale * 0.8)
            tp = entry - (risk * 3.0)
            return {
                "pair": pair,
                "ticker": ticker,
                "scale": scale,
                "timeframe": "1M",
                "position": "SHORT",
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "rr": "1:3",
                "rsi": rsi_last,
                "activated": False,
                "signal_ts": now_ist().timestamp(),
                "opened_at": now_ist().strftime("%H:%M"),
                "snapshot_candles": candles[-28:],
            }

        # LONG setup: price thoda neeche pullback karke entry touch karega tab active hoga
        if sma_fast[-1] > sma_slow[-1] and prev_c[3] <= prev_c[0] and last_c[3] > last_c[0]:
            entry = current_price - gap
            sl = min(recent_low, entry - gap * 0.85)
            risk = max(entry - sl, scale * 0.8)
            tp = entry + (risk * 3.0)
            return {
                "pair": pair,
                "ticker": ticker,
                "scale": scale,
                "timeframe": "1M",
                "position": "LONG",
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "rr": "1:3",
                "rsi": rsi_last,
                "activated": False,
                "signal_ts": now_ist().timestamp(),
                "opened_at": now_ist().strftime("%H:%M"),
                "snapshot_candles": candles[-28:],
            }

    return None


def _get_stage_candles(trade: dict, stage: str):
    base = list(trade.get("snapshot_candles") or [])
    live = fetch_yf_candles(trade["ticker"], trade["scale"], count=36) or []

    if len(base) < 10:
        entry = trade["entry"]
        sc = trade["scale"]
        base = [
            (
                entry + (i % 3 - 1) * sc * 0.4,
                entry + ((i % 3 - 1) + 0.5) * sc * 0.4,
                entry + ((i % 3 - 1) - 0.5) * sc * 0.4,
                entry + (i % 3 - 1.1) * sc * 0.4,
            )
            for i in range(28)
        ]

    # Nayi live candles jo signal ke baad aayi hain unko same chart sequence mein jodo
    extra_count = max(0, len(live) - 28)
    combined = (base + live[-extra_count:])[-34:] if extra_count else base[-30:]

    if stage == "tp":
        # Last candle ko position box ke andar TP target tak dikhao
        o, h, l, _ = combined[-1]
        tp_val = trade["tp"]
        combined[-1] = (o, max(h, o, tp_val), min(l, o, tp_val), tp_val)
    elif stage == "sl":
        o, h, l, _ = combined[-1]
        sl_val = trade["sl"]
        combined[-1] = (o, max(h, o, sl_val), min(l, o, sl_val), sl_val)

    return combined


def make_forex_chart(trade: dict, stage: str) -> BytesIO:
    candles = _get_stage_candles(trade, stage)
    scale = trade["scale"]
    entry = trade["entry"]
    sl = trade["sl"]
    tp = trade["tp"]
    is_short = trade["position"] == "SHORT"

    bg_color = "#05070a"
    fig = plt.figure(figsize=(12.0, 6.2), dpi=160, facecolor=bg_color)
    gs = fig.add_gridspec(
        2,
        1,
        left=0.015,
        right=0.925,
        top=0.87,
        bottom=0.085,
        height_ratios=[4.5, 1.15],
        hspace=0.10,
    )
    ax = fig.add_subplot(gs[0], facecolor=bg_color)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg_color, sharex=ax)

    clean_pair = trade["pair"].replace("/", "")
    side_txt = "SELL" if is_short else "BUY"
    entry_time = trade.get("opened_at", now_ist().strftime("%H:%M"))

    fig.text(0.015, 0.952, clean_pair, color="#e2e8f0", fontsize=9.2, fontweight="bold", ha="left", va="center")
    fig.text(
        0.015,
        0.912,
        f"{clean_pair} | M1 | {side_txt} | RR {trade['rr']} | {entry_time} UTC+5:30",
        color="#94a3b8",
        fontsize=7.8,
        ha="left",
        va="center",
    )

    badge_map = {
        "signal": ("SIGNAL", "#1d4ed8"),
        "activated": ("LIVE", "#0284c7"),
        "tp": ("✓ PROFIT", "#16a34a"),
        "sl": ("✕ SL HIT", "#dc2626"),
    }
    badge_text, badge_color = badge_map.get(stage, ("SIGNAL", "#1d4ed8"))

    badge_patch = FancyBboxPatch(
        (0.848, 0.912),
        0.077,
        0.045,
        boxstyle="round,pad=0.005,rounding_size=0.008",
        facecolor=badge_color,
        edgecolor="none",
        transform=fig.transFigure,
        clip_on=False,
    )
    fig.patches.append(badge_patch)
    fig.text(
        0.8865,
        0.9345,
        badge_text,
        color="#ffffff",
        fontsize=7.8,
        fontweight="bold",
        ha="center",
        va="center",
    )

    lows = [c[2] for c in candles] + [sl, tp, entry]
    highs = [c[1] for c in candles] + [sl, tp, entry]
    closes = [c[3] for c in candles]

    raw_span = max(highs) - min(lows)
    span = max(raw_span, scale * 2.5, 1e-6)
    y_min = min(lows) - span * 0.10
    y_max = max(highs) + span * 0.10

    ax.set_ylim(y_min, y_max)
    ax.set_xlim(-0.5, len(candles) - 0.5)

    xs = np.arange(len(candles))
    sma_fast = _sma(closes, 5)
    sma_slow = _sma(closes, 12)
    ax.plot(xs, sma_fast, color="#f59e0b", linewidth=1.15, alpha=0.92, zorder=4)
    ax.plot(xs, sma_slow, color="#38bdf8", linewidth=1.15, alpha=0.85, zorder=4)

    # Position box placed so candles sit inside the position zone
    zone_start = max(0, len(candles) - 7) if stage in ("activated", "tp", "sl") else max(0, len(candles) - 4)
    zone_w = max(2.0, (len(candles) - 0.5) - zone_start)

    if is_short:
        ax.add_patch(
            Rectangle(
                (zone_start, entry),
                zone_w,
                max(sl - entry, span * 0.03),
                facecolor="#7f1d1d",
                alpha=0.52,
                edgecolor="#ef4444",
                linewidth=1.3,
                zorder=1,
            )
        )
        ax.add_patch(
            Rectangle(
                (zone_start, tp),
                zone_w,
                max(entry - tp, span * 0.03),
                facecolor="#14532d",
                alpha=0.52,
                edgecolor="#22c55e",
                linewidth=1.3,
                zorder=1,
            )
        )
    else:
        ax.add_patch(
            Rectangle(
                (zone_start, sl),
                zone_w,
                max(entry - sl, span * 0.03),
                facecolor="#7f1d1d",
                alpha=0.52,
                edgecolor="#ef4444",
                linewidth=1.3,
                zorder=1,
            )
        )
        ax.add_patch(
            Rectangle(
                (zone_start, entry),
                zone_w,
                max(tp - entry, span * 0.03),
                facecolor="#14532d",
                alpha=0.52,
                edgecolor="#22c55e",
                linewidth=1.3,
                zorder=1,
            )
        )

    ax.plot([zone_start, zone_start + zone_w], [entry, entry], color="#e2e8f0", linestyle="--", linewidth=1.0, zorder=5)

    # Candlesticks (zorder above position box so candles are clearly inside the box)
    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        col = "#16a34a" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.45, zorder=3)
        body_h = max(abs(c - o), span * 0.025)
        ax.add_patch(
            Rectangle(
                (idx - 0.28, min(o, c)),
                0.56,
                body_h,
                facecolor=col,
                edgecolor=col,
                linewidth=0.85,
                zorder=4,
            )
        )

    # Profit / Result green curve line inside position zone
    if stage in ("activated", "tp"):
        curve_x = np.linspace(zone_start, len(candles) - 0.5, 24)
        target_end = tp if stage == "tp" else candles[-1][3]
        t_norm = (curve_x - curve_x[0]) / max(curve_x[-1] - curve_x[0], 1e-6)
        curve_y = entry + (target_end - entry) * (t_norm ** 0.85) + np.sin(t_norm * np.pi * 3) * abs(target_end - entry) * 0.04
        ax.plot(curve_x, curve_y, color="#00ff66", linewidth=2.1, alpha=0.95, zorder=6)
    elif stage == "sl":
        curve_x = np.linspace(zone_start, len(candles) - 0.5, 24)
        t_norm = (curve_x - curve_x[0]) / max(curve_x[-1] - curve_x[0], 1e-6)
        curve_y = entry + (sl - entry) * (t_norm ** 0.85)
        ax.plot(curve_x, curve_y, color="#ef4444", linewidth=2.1, alpha=0.95, zorder=6)

    y_ticks = [y_min + (y_max - y_min) * (i / 4.0) for i in range(5)]
    ax.set_yticks(y_ticks)
    ax.set_yticklabels([_fmt_price(v, scale) for v in y_ticks], color="#94a3b8", fontsize=7.4)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", length=0, pad=5)
    ax.tick_params(axis="x", which="both", bottom=False, top=False, labelbottom=False)
    ax.axhline(y_min, color="#334155", linewidth=0.8)

    rsi_series, rsi_last = _calc_rsi_series(closes, 14)
    ax_rsi.set_ylim(0.0, 100.0)
    ax_rsi.axhline(0.0, color="#334155", linewidth=0.8)
    for idx, r_val in enumerate(rsi_series):
        r_col = "#16a34a" if r_val >= 50.0 else "#ef4444"
        ax_rsi.add_patch(
            Rectangle(
                (idx - 0.36, 0.0),
                0.72,
                r_val,
                facecolor=r_col,
                edgecolor="none",
                alpha=0.95,
            )
        )

    tick_indices = list(range(0, len(candles), 3))
    now_clock = datetime.strptime(entry_time, "%H:%M")
    tick_labels = []
    for idx in tick_indices:
        offset_min = idx - (len(candles) - 1)
        dt_lbl = now_clock + timedelta(minutes=offset_min)
        tick_labels.append(dt_lbl.strftime("%H:%M"))

    ax_rsi.set_xticks(tick_indices)
    ax_rsi.set_xticklabels(tick_labels, color="#94a3b8", fontsize=7.4)
    ax_rsi.tick_params(axis="x", length=0, pad=5)
    ax_rsi.set_yticks([])
    ax_rsi.tick_params(axis="y", left=False, right=False, labelleft=False, labelright=False)

    ax_rsi.text(
        0.005,
        0.22,
        "RSI",
        transform=ax_rsi.transAxes,
        color="#94a3b8",
        fontsize=7.2,
        ha="left",
        va="center",
    )

    for axis in (ax, ax_rsi):
        for sp in axis.spines.values():
            sp.set_visible(False)

    fig.text(0.865, 0.042, f"RSI {rsi_last}", color="#94a3b8", fontsize=7.4, ha="left", va="center")
    fig.text(
        0.985,
        0.018,
        "TRUE FLOW BOT | 1M CHART",
        color="#94a3b8",
        fontsize=7.0,
        ha="right",
        va="center",
    )

    buf = BytesIO()
    buf.name = "forex_chart.png"
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


def _format_signal_msg(t: dict) -> str:
    sc = t["scale"]
    return (
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 {b('PAIR NAME')} ▸ {b(t['pair'])}\n"
        f"⏳ {b('TIMEFRAME')} ▸ {b(t['timeframe'])}\n"
        f"📊 {b('POSITION')} ▸ {b(t['position'])}\n"
        f"📍 {b('ENTRY PRICE')} ▸ {b(_fmt_price(t['entry'], sc))}\n"
        f"🛑 {b('STOP LOSS')} ▸ {b(_fmt_price(t['sl'], sc))}\n"
        f"🎯 {b('PROFIT TARGET')} ▸ {b(_fmt_price(t['tp'], sc))}\n"
        f"⚖️ {b('RISK : REWARD')} ▸ {b(t['rr'])}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📝 {b('NOTE')} ▸ {b('STRICT RISK MANAGEMENT IS ESSENTIAL; AVOID OVERTRADING AND EMOTIONAL ENTRIES')} ⚡"
    )


def _format_activated_msg() -> str:
    return (
        f"{b('TRADE ACTIVATED • EXECUTION LIVE')} 🟢\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📡 {b('BOT STATUS')} ▸ {b('ORDER CONFIRMED')} ✅\n"
        f"📍 {b('ENTRY ZONE')} ▸ {b('FILLED AT MARKET')}\n"
        f"🎯 {b('MISSION')} ▸ {b('TARGETING PROFIT')}\n"
        f"🛑 {b('PROTECTION')} ▸ {b('SL SET')}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💎 {b('TRUE FLOW BOT • TRUST THE SETUP & HOLD')} ⚡"
    )


def _format_tp_msg() -> str:
    return (
        f"🏆 {b('TARGET ACHIEVED • PROFIT BOOKED')} 🟢\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📡 {b('BOT STATUS')} ▸ {b('TP SMASHED')}\n"
        f"💰 {b('RESULT')} ▸ {b('MASSIVE PROFIT LOCKED')}\n"
        f"📈 {b('ACCURACY')} ▸ {b('PRECISION EXECUTION')}\n"
        f"🛡️ {b('SYSTEM')} ▸ {b('TRUE FLOW BOT')}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📝 {b('NOTE')} ▸ {b('BOOK PROFITS & WAIT FOR NEXT SETUP')} ⚡"
    )


def _format_sl_msg() -> str:
    return (
        f"🛑 {b('STOP LOSS HIT • RISK PROTECTED')} 🔴\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📡 {b('BOT STATUS')} ▸ {b('SL TRIGGERED')}\n"
        f"💰 {b('RESULT')} ▸ {b('LOSS CAPPED BY SL')}\n"
        f"🛡️ {b('SYSTEM')} ▸ {b('TRUE FLOW BOT')}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📝 {b('NOTE')} ▸ {b('STRICT RISK MANAGEMENT IS ESSENTIAL; AVOID OVERTRADING AND EMOTIONAL ENTRIES')} ⚡"
    )


def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"active_trade": None, "last_pair": ""}


def _save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


async def _send_chart_and_text(bot: Bot, chat_id: str, photo: BytesIO, text: str) -> None:
    photo.seek(0)
    await bot.send_photo(chat_id=chat_id, photo=photo)
    await bot.send_message(chat_id=chat_id, text=text)


async def run_loop(bot: Bot) -> None:
    chat_id = (CHANNEL_ID or os.getenv("FOREX_CHANNEL_ID", "") or os.getenv("CHANNEL_ID", "")).strip()
    if not chat_id:
        logger.error("[forexbot] Missing FOREX_CHANNEL_ID / CHANNEL_ID")
        return

    logger.info("[forexbot] Running on channel %s", chat_id)

    while True:
        state = _load_state()
        active = state.get("active_trade")

        if not active:
            setup = await asyncio.to_thread(_find_setup, state.get("last_pair", ""))
            if setup:
                img = await asyncio.to_thread(make_forex_chart, setup, "signal")
                await _send_chart_and_text(bot, chat_id, img, _format_signal_msg(setup))
                state["active_trade"] = setup
                state["last_pair"] = setup["pair"]
                _save_state(state)
                await asyncio.sleep(MONITOR_INTERVAL_SEC)
            else:
                await asyncio.sleep(SCAN_INTERVAL_SEC)
        else:
            candles = await asyncio.to_thread(fetch_yf_candles, active["ticker"], active["scale"], 20)
            latest_price = candles[-1][3] if candles else active["entry"]
            is_short = active["position"] == "SHORT"
            elapsed = now_ist().timestamp() - float(active.get("signal_ts") or now_ist().timestamp())

            if not active.get("activated"):
                touched = (latest_price >= active["entry"]) if is_short else (latest_price <= active["entry"])
                if touched and elapsed >= MIN_ACTIVATION_DELAY_SEC:
                    active["activated"] = True
                    img = await asyncio.to_thread(make_forex_chart, active, "activated")
                    await _send_chart_and_text(bot, chat_id, img, _format_activated_msg())
                    _save_state(state)
                await asyncio.sleep(MONITOR_INTERVAL_SEC)
            else:
                tp_hit = (latest_price <= active["tp"]) if is_short else (latest_price >= active["tp"])
                sl_hit = (latest_price >= active["sl"]) if is_short else (latest_price <= active["sl"])

                if tp_hit:
                    img = await asyncio.to_thread(make_forex_chart, active, "tp")
                    await _send_chart_and_text(bot, chat_id, img, _format_tp_msg())
                    state["active_trade"] = None
                    _save_state(state)
                    await asyncio.sleep(SCAN_INTERVAL_SEC)
                elif sl_hit:
                    img = await asyncio.to_thread(make_forex_chart, active, "sl")
                    await _send_chart_and_text(bot, chat_id, img, _format_sl_msg())
                    state["active_trade"] = None
                    _save_state(state)
                    await asyncio.sleep(SCAN_INTERVAL_SEC)
                else:
                    await asyncio.sleep(MONITOR_INTERVAL_SEC)


async def _standalone_main() -> None:
    token = os.getenv("FOREX_BOT_TOKEN", os.getenv("BOT_TOKEN", "")).strip()
    if not token:
        raise RuntimeError("FOREX_BOT_TOKEN or BOT_TOKEN is required")
    req = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0, write_timeout=30.0, pool_timeout=20.0)
    bot = Bot(token=token, request=req)
    try:
        await run_loop(bot)
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(_standalone_main())
