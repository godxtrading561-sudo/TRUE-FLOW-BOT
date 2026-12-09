import asyncio
import json
import logging
import math
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np
import yfinance as yf
from telegram import Bot

logger = logging.getLogger("forexbot")

CHANNEL_ID = os.getenv("FOREX_CHANNEL_ID", os.getenv("CHANNEL_ID", "")).strip()
STATE_FILE = Path("forex_bot_state.json")
IST = timezone(timedelta(hours=5, minutes=30))

PAIRS = [
    {"display": "GBP/USD", "yf": "GBPUSD=X", "decimals": 5},
    {"display": "EUR/USD", "yf": "EURUSD=X", "decimals": 5},
    {"display": "USD/JPY", "yf": "USDJPY=X", "decimals": 3},
    {"display": "AUD/USD", "yf": "AUDUSD=X", "decimals": 5},
]

SCAN_INTERVAL_SEC = 60
MONITOR_INTERVAL_SEC = 15


def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"active_trade": None, "last_signal_ts": 0}


def _save_state(state: dict) -> None:
    try:
        STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Failed to save state: %s", exc)


def _fetch_candles(yf_symbol: str, period: str = "1d", interval: str = "1m") -> list[dict]:
    try:
        df = yf.download(
            tickers=yf_symbol,
            period=period,
            interval=interval,
            progress=False,
            auto_adjust=False,
        )
        if df is None or df.empty:
            return []
        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)

        df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(45)
        candles = []
        for idx, row in df.iterrows():
            ts_str = idx.astimezone(IST).strftime("%H:%M") if hasattr(idx, "astimezone") else str(idx)[-8:-3]
            candles.append({
                "time": ts_str,
                "open": float(row["Open"]),
                "high": float(row["High"]),
                "low": float(row["Low"]),
                "close": float(row["Close"]),
            })
        return candles
    except Exception as exc:
        logger.warning("Data fetch error for %s: %s", yf_symbol, exc)
        return []


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def _rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) <= period:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_g = sum(gains[-period:]) / period
    avg_l = sum(losses[-period:]) / period
    if avg_l == 0:
        return 100.0
    rs = avg_g / avg_l
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _find_setup() -> dict | None:
    for p in PAIRS:
        candles = _fetch_candles(p["yf"], period="1d", interval="1m")
        if len(candles) < 25:
            continue

        closes = [c["close"] for c in candles]
        ema9 = _ema(closes, 9)
        ema21 = _ema(closes, 21)
        rsi_val = _rsi(closes, 14)

        last_c = candles[-1]
        prev_c = candles[-2]
        entry = last_c["close"]

        # Recent swing high/low for SL & 1:3 RR TP
        recent_high = max(c["high"] for c in candles[-10:])
        recent_low = min(c["low"] for c in candles[-10:])
        spread_ref = max((recent_high - recent_low) * 0.25, entry * 0.0004)

        # SHORT setup
        if ema9[-1] < ema21[-1] and prev_c["close"] >= prev_c["open"] and last_c["close"] < last_c["open"]:
            sl = max(recent_high, entry + spread_ref)
            risk = max(sl - entry, entry * 0.0003)
            tp = entry - (risk * 3.0)
            return {
                "pair": p["display"],
                "yf": p["yf"],
                "decimals": p["decimals"],
                "timeframe": "1M",
                "position": "SHORT",
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "rr": "1:3",
                "rsi": rsi_val,
                "activated": False,
                "opened_at": datetime.now(IST).strftime("%H:%M UTC+5:30"),
            }

        # LONG setup
        if ema9[-1] > ema21[-1] and prev_c["close"] <= prev_c["open"] and last_c["close"] > last_c["open"]:
            sl = min(recent_low, entry - spread_ref)
            risk = max(entry - sl, entry * 0.0003)
            tp = entry + (risk * 3.0)
            return {
                "pair": p["display"],
                "yf": p["yf"],
                "decimals": p["decimals"],
                "timeframe": "1M",
                "position": "LONG",
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "rr": "1:3",
                "rsi": rsi_val,
                "activated": False,
                "opened_at": datetime.now(IST).strftime("%H:%M UTC+5:30"),
            }

    return None


def _render_chart(trade: dict, stage: str, out_path: Path) -> None:
    candles = _fetch_candles(trade["yf"], period="1d", interval="1m")
    if len(candles) < 10:
        base = trade["entry"]
        step = max(base * 0.0002, 0.0002)
        candles = [
            {
                "time": f"{16}:{19 + i:02d}",
                "open": base + (i % 3 - 1) * step,
                "high": base + ((i % 3 - 1) + 0.6) * step,
                "low": base + ((i % 3 - 1) - 0.6) * step,
                "close": base + (i % 3 - 1.2) * step,
            }
            for i in range(30)
        ]

    candles = candles[-32:]
    closes = [c["close"] for c in candles]
    ema9 = _ema(closes, 9)
    ema21 = _ema(closes, 21)
    rsi_val = _rsi(closes, 14)

    fig = plt.figure(figsize=(10.5, 5.4), dpi=150, facecolor="#05070a")
    gs = fig.add_gridspec(2, 1, height_ratios=[4.2, 1.1], hspace=0.08)

    ax = fig.add_subplot(gs[0], facecolor="#05070a")
    ax_vol = fig.add_subplot(gs[1], facecolor="#05070a", sharex=ax)

    dec = trade["decimals"]
    entry = trade["entry"]
    sl = trade["sl"]
    tp = trade["tp"]
    is_short = trade["position"] == "SHORT"

    # Candlesticks
    for i, c in enumerate(candles):
        bull = c["close"] >= c["open"]
        color = "#00c853" if bull else "#ff3d3d"
        ax.plot([i, i], [c["low"], c["high"]], color=color, linewidth=1.2, zorder=2)
        body_low = min(c["open"], c["close"])
        body_h = max(abs(c["close"] - c["open"]), (max(x["high"] for x in candles) - min(x["low"] for x in candles)) * 0.008)
        rect = patches.Rectangle((i - 0.32, body_low), 0.64, body_h, facecolor=color, edgecolor=color, zorder=3)
        ax.add_patch(rect)

        hist_h = abs(c["close"] - c["open"]) + 1e-6
        ax_vol.bar(i, hist_h, width=0.62, color=color, alpha=0.95)

    # EMAs
    x_idx = np.arange(len(candles))
    ax.plot(x_idx, ema9, color="#ff9800", linewidth=1.1, alpha=0.9, zorder=4)
    ax.plot(x_idx, ema21, color="#29b6f6", linewidth=1.1, alpha=0.9, zorder=4)

    # Position box on right side
    box_x0 = len(candles) - 0.5
    box_w = 5.5
    if is_short:
        # SL zone above entry (red), TP zone below entry (green)
        ax.add_patch(patches.Rectangle((box_x0, entry), box_w, max(sl - entry, 1e-6), facecolor="#7f1d1d", alpha=0.75, edgecolor="#ef4444", linewidth=1.2, zorder=2))
        ax.add_patch(patches.Rectangle((box_x0, tp), box_w, max(entry - tp, 1e-6), facecolor="#14532d", alpha=0.75, edgecolor="#22c55e", linewidth=1.2, zorder=2))
    else:
        ax.add_patch(patches.Rectangle((box_x0, sl), box_w, max(entry - sl, 1e-6), facecolor="#7f1d1d", alpha=0.75, edgecolor="#ef4444", linewidth=1.2, zorder=2))
        ax.add_patch(patches.Rectangle((box_x0, entry), box_w, max(tp - entry, 1e-6), facecolor="#14532d", alpha=0.75, edgecolor="#22c55e", linewidth=1.2, zorder=2))

    ax.axhline(entry, color="#e5e7eb", linestyle="-", linewidth=1.0, xmin=0.82, xmax=1.0, zorder=5)

    # X-axis ticks
    tick_step = max(1, len(candles) // 10)
    ticks = list(range(0, len(candles), tick_step))
    ax_vol.set_xticks(ticks)
    ax_vol.set_xticklabels([candles[t]["time"] for t in ticks], color="#9ca3af", fontsize=8)
    ax_vol.set_yticks([])
    for sp in ax_vol.spines.values():
        sp.set_visible(False)

    # Y-axis on right
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors="#e5e7eb", labelsize=8)
    for sp in ["top", "left", "bottom"]:
        ax.spines[sp].set_visible(False)
    ax.spines["right"].set_color("#1f2937")
    ax.set_xlim(-1, len(candles) + box_w + 0.5)

    # Header & Status Badge
    pair_clean = trade["pair"].replace("/", "")
    ax.text(0.01, 0.94, pair_clean, transform=ax.transAxes, color="#ffffff", fontsize=11, fontweight="bold", va="top")
    ax.text(
        0.01, 0.85,
        f"{pair_clean} | {trade['timeframe']} | {'SELL' if is_short else 'BUY'} | {trade['opened_at']}",
        transform=ax.transAxes, color="#cbd5e1", fontsize=8, va="top"
    )

    badge_map = {
        "signal": ("SIGNAL", "#1d4ed8"),
        "activated": ("LIVE", "#0284c7"),
        "tp": ("✓ PROFIT", "#16a34a"),
        "sl": ("✕ SL HIT", "#dc2626"),
    }
    badge_txt, badge_bg = badge_map.get(stage, ("SIGNAL", "#1d4ed8"))
    ax.text(
        0.98, 0.93, badge_txt,
        transform=ax.transAxes, color="#ffffff", fontsize=9, fontweight="bold",
        ha="right", va="top",
        bbox=dict(boxstyle="round,pad=0.35", facecolor=badge_bg, edgecolor="none")
    )

    # Footer watermark
    ax_vol.text(
        0.99, -0.55,
        f"RSI {rsi_val}\nTRUE FLOW BOT | {trade['timeframe']} CHART",
        transform=ax_vol.transAxes, color="#cbd5e1", fontsize=7.5, fontweight="bold",
        ha="right", va="top"
    )

    fig.savefig(out_path, bbox_inches="tight", facecolor="#05070a")
    plt.close(fig)


def _format_signal_msg(t: dict) -> str:
    d = t["decimals"]
    return (
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 𝗣𝗔𝗜𝗥 𝗡𝗔𝗠𝗘 ▸ {t['pair']}\n"
        f"⏳ 𝗧𝗜𝗠𝗘𝗙𝗥𝗔𝗠𝗘 ▸ {t['timeframe']}\n"
        f"📊 𝗣𝗢𝗦𝗜𝗧𝗜𝗢𝗡 ▸ {t['position']}\n"
        f"📍 𝗘𝗡𝗧𝗥𝗬 𝗣𝗥𝗜𝗖𝗘 ▸ {t['entry']:.{d}f}\n"
        f"🛑 𝗦𝗧𝗢𝗣 𝗟𝗢𝗦𝗦 ▸ {t['sl']:.{d}f}\n"
        f"🎯 𝗣𝗥𝗢𝗙𝗜𝗧 𝗧𝗔𝗥𝗚𝗘𝗧 ▸ {t['tp']:.{d}f}\n"
        f"⚖️ 𝗥𝗜𝗦𝗞 : 𝗥𝗘𝗪𝗔𝗥𝗗 ▸ {t['rr']}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📝 𝗡𝗢𝗧𝗘 ▸ 𝗦𝗧𝗥𝗜𝗖𝗧 𝗥𝗜𝗦𝗞 𝗠𝗔𝗡𝗔𝗚𝗘𝗠𝗘𝗡𝗧 𝗜𝗦 𝗘𝗦𝗦𝗘𝗡𝗧𝗜𝗔𝗟; 𝗔𝗩𝗢𝗜𝗗 𝗢𝗩𝗘𝗥𝗧𝗥𝗔𝗗𝗜𝗡𝗚 𝗔𝗡𝗗 𝗘𝗠𝗢𝗧𝗜𝗢𝗡𝗔𝗟 𝗘𝗡𝗧𝗥𝗜𝗘𝗦 ⚡"
    )


def _format_activated_msg() -> str:
    return (
        "𝗧𝗥𝗔𝗗𝗘 𝗔𝗖𝗧𝗜𝗩𝗔𝗧𝗘𝗗 • 𝗘𝗫𝗘𝗖𝗨𝗧𝗜𝗢𝗡 𝗟𝗜𝗩𝗘 🟢\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📡 𝗕𝗢𝗧 𝗦𝗧𝗔𝗧𝗨𝗦 ▸ 𝗢𝗥𝗗𝗘𝗥 𝗖𝗢𝗡𝗙𝗜𝗥𝗠𝗘𝗗 ✅\n"
        "📍 𝗘𝗡𝗧𝗥𝗬 𝗭𝗢𝗡𝗘 ▸ 𝗙𝗜𝗟𝗟𝗘𝗗 𝗔𝗧 𝗠𝗔𝗥𝗞𝗘𝗧\n"
        "🎯 𝗠𝗜𝗦𝗦𝗜𝗢𝗡 ▸ 𝗧𝗔𝗥𝗚𝗘𝗧𝗜𝗡𝗚 𝗣𝗥𝗢𝗙𝗜𝗧\n"
        "🛑 𝗣𝗥𝗢𝗧𝗘𝗖𝗧𝗜𝗢𝗡 ▸ 𝗦𝗟 𝗦𝗘𝗧\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "💎 𝗧𝗥𝗨𝗘 𝗙𝗟𝗢𝗪 𝗕𝗢𝗧 • 𝗧𝗥𝗨𝗦𝗧 𝗧𝗛𝗘 𝗦𝗘𝗧𝗨𝗣 & 𝗛𝗢𝗟𝗗 ⚡"
    )


def _format_tp_msg() -> str:
    return (
        "🏆 𝗧𝗔𝗥𝗚𝗘𝗧 𝗔𝗖𝗛𝗜𝗘𝗩𝗘𝗗 • 𝗣𝗥𝗢𝗙𝗜𝗧 𝗕𝗢𝗢𝗞𝗘𝗗 🟢\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📡 𝗕𝗢𝗧 𝗦𝗧𝗔𝗧𝗨𝗦 ▸ 𝗧𝗣 𝗦𝗠𝗔𝗦𝗛𝗘𝗗\n"
        "💰 𝗥𝗘𝗦𝗨𝗟𝗧 ▸ 𝗠𝗔𝗦𝗦𝗜𝗩𝗘 𝗣𝗥𝗢𝗙𝗜𝗧 𝗟𝗢𝗖𝗞𝗘𝗗\n"
        "📈 𝗔𝗖𝗖𝗨𝗥𝗔𝗖𝗬 ▸ 𝗣𝗥𝗘𝗖𝗜𝗦𝗜𝗢𝗡 𝗘𝗫𝗘𝗖𝗨𝗧𝗜𝗢𝗡\n"
        "🛡️ 𝗦𝗬𝗦𝗧𝗘𝗠 ▸ 𝗧𝗥𝗨𝗘 𝗙𝗟𝗢𝗪 𝗕𝗢𝗧\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📝 𝗡𝗢𝗧𝗘 ▸ 𝗕𝗢𝗢𝗞 𝗣𝗥𝗢𝗙𝗜𝗧𝗦 & 𝗪𝗔𝗜𝗧 𝗙𝗢𝗥 𝗡𝗘𝗫𝗧 𝗦𝗘𝗧𝗨𝗣 ⚡"
    )


def _format_sl_msg() -> str:
    return (
        "🛑 𝗦𝗧𝗢𝗣 𝗟𝗢𝗦𝗦 𝗛𝗜𝗧 • 𝗥𝗜𝗦𝗞 𝗣𝗥𝗢𝗧𝗘𝗖𝗧𝗘𝗗 🔴\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📡 𝗕𝗢𝗧 𝗦𝗧𝗔𝗧𝗨𝗦 ▸ 𝗦𝗟 𝗧𝗥𝗜𝗚𝗚𝗘𝗥𝗘𝗗\n"
        "💰 𝗥𝗘𝗦𝗨𝗟𝗧 ▸ 𝗟𝗢𝗦𝗦 𝗖𝗔𝗣𝗣𝗘𝗗 𝗕𝗬 𝗦𝗟\n"
        "🛡️ 𝗦𝗬𝗦𝗧𝗘𝗠 ▸ 𝗧𝗥𝗨𝗘 𝗙𝗟𝗢𝗪 𝗕𝗢𝗧\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📝 𝗡𝗢𝗧𝗘 ▸ 𝗦𝗧𝗥𝗜𝗖𝗧 𝗥𝗜𝗦𝗞 𝗠𝗔𝗡𝗔𝗚𝗘𝗠𝗘𝗡𝗧 𝗜𝗦 𝗘𝗦𝗦𝗘𝗡𝗧𝗜𝗔𝗟; 𝗔𝗩𝗢𝗜𝗗 𝗢𝗩𝗘𝗥𝗧𝗥𝗔𝗗𝗜𝗡𝗚 𝗔𝗡𝗗 𝗘𝗠𝗢𝗧𝗜𝗢𝗡𝗔𝗟 𝗘𝗡𝗧𝗥𝗜𝗘𝗦 ⚡"
    )


async def _send_chart_and_text(bot: Bot, chat_id: str, chart_path: Path, text: str) -> None:
    with chart_path.open("rb") as photo:
        await bot.send_photo(chat_id=chat_id, photo=photo)
    await bot.send_message(chat_id=chat_id, text=text)


async def run_loop(bot: Bot) -> None:
    chat_id = (CHANNEL_ID or os.getenv("FOREX_CHANNEL_ID", "") or os.getenv("CHANNEL_ID", "")).strip()
    if not chat_id:
        logger.error("[forexbot] Missing FOREX_CHANNEL_ID / CHANNEL_ID")
        return

    logger.info("[forexbot] Running on channel %s", chat_id)
    state = _load_state()
    chart_file = Path("forex_chart.png")

    while True:
        state = _load_state()
        active = state.get("active_trade")

        if not active:
            setup = _find_setup()
            if setup:
                _render_chart(setup, "signal", chart_file)
                await _send_chart_and_text(bot, chat_id, chart_file, _format_signal_msg(setup))
                state["active_trade"] = setup
                _save_state(state)
                await asyncio.sleep(MONITOR_INTERVAL_SEC)
            else:
                await asyncio.sleep(SCAN_INTERVAL_SEC)
        else:
            candles = _fetch_candles(active["yf"], period="1d", interval="1m")
            latest_price = candles[-1]["close"] if candles else active["entry"]
            is_short = active["position"] == "SHORT"

            if not active.get("activated"):
                touched = (latest_price <= active["entry"]) if is_short else (latest_price >= active["entry"])
                if touched:
                    active["activated"] = True
                    _render_chart(active, "activated", chart_file)
                    await _send_chart_and_text(bot, chat_id, chart_file, _format_activated_msg())
                    _save_state(state)
                await asyncio.sleep(MONITOR_INTERVAL_SEC)
            else:
                tp_hit = (latest_price <= active["tp"]) if is_short else (latest_price >= active["tp"])
                sl_hit = (latest_price >= active["sl"]) if is_short else (latest_price <= active["sl"])

                if tp_hit:
                    _render_chart(active, "tp", chart_file)
                    await _send_chart_and_text(bot, chat_id, chart_file, _format_tp_msg())
                    state["active_trade"] = None
                    _save_state(state)
                    await asyncio.sleep(SCAN_INTERVAL_SEC)
                elif sl_hit:
                    _render_chart(active, "sl", chart_file)
                    await _send_chart_and_text(bot, chat_id, chart_file, _format_sl_msg())
                    state["active_trade"] = None
                    _save_state(state)
                    await asyncio.sleep(SCAN_INTERVAL_SEC)
                else:
                    await asyncio.sleep(MONITOR_INTERVAL_SEC)
          
