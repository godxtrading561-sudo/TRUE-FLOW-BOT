import asyncio
import io
import json
import logging
import os
import random
import signal
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle
from telegram import Bot
from telegram.constants import ParseMode
from telegram.request import HTTPXRequest

try:
    import yfinance as yf
except Exception:
    yf = None

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("forexbot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("forex_bot_state.json")

BOT_TOKEN = (
    os.getenv("FOREX_BOT_TOKEN", "").strip()
    or os.getenv("BOT_TOKEN", "").strip()
)
CHANNEL_ID = (
    os.getenv("FOREX_CHANNEL_ID", "").strip()
    or os.getenv("CHANNEL_ID", "").strip()
)

SCAN_INTERVAL_SEC = 15
MONITOR_INTERVAL_SEC = 10

PAIRS = [
    ("EUR/USD", 1.08450, 0.00010, "EURUSD=X"),
    ("GBP/USD", 1.26320, 0.00010, "GBPUSD=X"),
    ("USD/JPY", 154.650, 0.01000, "JPY=X"),
    ("USD/CHF", 0.88420, 0.00010, "CHF=X"),
    ("AUD/USD", 0.65480, 0.00010, "AUDUSD=X"),
    ("USD/CAD", 1.36840, 0.00010, "CAD=X"),
    ("EUR/JPY", 167.250, 0.01000, "EURJPY=X"),
    ("GBP/JPY", 195.420, 0.01000, "GBPJPY=X"),
]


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


def fmt_price(val: float, scale: float) -> str:
    if scale >= 1.0:
        return f"{val:.2f}"
    if scale >= 0.01:
        return f"{val:.3f}"
    return f"{val:.5f}"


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


def fetch_yf_candles(ticker: str, scale: float, count: int = 40, interval: str = "5m"):
    if yf is None:
        return None
    try:
        df = yf.download(
            tickers=ticker,
            period="2d",
            interval=interval,
            progress=False,
            auto_adjust=False,
            threads=False,
        )
        if df is None or df.empty:
            return None
        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        if not set(["Open", "High", "Low", "Close"]).issubset(df.columns):
            return None
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        if len(df) < 25:
            return None
        raw = []
        for _, row in df.tail(count).iterrows():
            o, h, l, c = float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"])
            if h >= max(o, c) and l <= min(o, c):
                raw.append((o, h, l, c))
        if len(raw) >= 25:
            return stitch_candles_clean(raw, scale)
    except Exception as exc:
        logger.warning("yfinance error (%s): %s", ticker, exc)
    return None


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


def find_forex_setup(last_pair: str = "") -> Optional[dict]:
    pool = [p for p in PAIRS if p[0] != last_pair]
    random.shuffle(pool)

    # M5 timeframe + 1:2 RR avoids noisy M1 1:3 stop-outs
    tf = "M5"
    yf_interval = "5m"

    for pair, _, scale, ticker in pool:
        candles = fetch_yf_candles(ticker, scale, count=40, interval=yf_interval)
        if not candles or len(candles) < 25:
            continue

        closes = [c[3] for c in candles]
        ema_9 = ema_values(closes, 9)
        ema_21 = ema_values(closes, 21)
        ema_50 = ema_values(closes, 50)
        rsi_val = rsi_values(closes, 14)

        last_o, _, _, last_c = candles[-1]
        prev_o, _, _, prev_c = candles[-2]

        recent_high = max(c[1] for c in candles[-12:])
        recent_low = min(c[2] for c in candles[-12:])
        if (recent_high - recent_low) < scale * 4:
            continue

        avg_range = sum(c[1] - c[2] for c in candles[-14:]) / 14.0
        risk = max(avg_range * 1.35, scale * 5.0)
        reward = risk * 2.0

        # LONG setup
        if ema_9[-1] > ema_21[-1] > ema_50[-1] and 48.0 <= rsi_val[-1] <= 65.0:
            if last_c > last_o and prev_c <= prev_o and last_c > prev_c:
                entry = round(last_c, 5 if scale < 0.01 else 3)
                sl = round(entry - risk, 5 if scale < 0.01 else 3)
                tp = round(entry + reward, 5 if scale < 0.01 else 3)
                return {
                    "pair": pair,
                    "ticker": ticker,
                    "timeframe": tf,
                    "side": "LONG",
                    "entry": entry,
                    "sl": sl,
                    "tp": tp,
                    "rr": "1:2",
                    "scale": scale,
                    "opened_at": datetime.now(IST).strftime("%H:%M"),
                    "candles": candles,
                }

        # SHORT setup
        if ema_9[-1] < ema_21[-1] < ema_50[-1] and 35.0 <= rsi_val[-1] <= 52.0:
            if last_c < last_o and prev_c >= prev_o and last_c < prev_c:
                entry = round(last_c, 5 if scale < 0.01 else 3)
                sl = round(entry + risk, 5 if scale < 0.01 else 3)
                tp = round(entry - reward, 5 if scale < 0.01 else 3)
                return {
                    "pair": pair,
                    "ticker": ticker,
                    "timeframe": tf,
                    "side": "SHORT",
                    "entry": entry,
                    "sl": sl,
                    "tp": tp,
                    "rr": "1:2",
                    "scale": scale,
                    "opened_at": datetime.now(IST).strftime("%H:%M"),
                    "candles": candles,
                }

    return None


def make_forex_chart(trade: dict, stage: str = "signal", live_candles: Optional[list] = None) -> bytes:
    candles = list(live_candles or trade["candles"])
    scale = trade["scale"]
    side = trade["side"]
    entry = trade["entry"]
    sl = trade["sl"]
    tp = trade["tp"]
    pair = trade["pair"]
    tf = trade["timeframe"]

    bg_color = "#08090c"
    fig = plt.figure(figsize=(10.0, 5.2), dpi=160, facecolor=bg_color)
    gs = fig.add_gridspec(2, 1, height_ratios=[4.3, 1.15], hspace=0.06)
    ax = fig.add_subplot(gs[0], facecolor=bg_color)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg_color)

    clean_pair = pair.replace("/", "")
    ax.text(0.015, 0.955, clean_pair, transform=ax.transAxes, color="#f1f5f9", fontsize=12, fontweight="bold", va="top")
    ax.text(
        0.015,
        0.885,
        f"{clean_pair} | {tf} | {side} | Entry {fmt_price(entry, scale)} | SL {fmt_price(sl, scale)} | TP {fmt_price(tp, scale)}",
        transform=ax.transAxes,
        color="#94a3b8",
        fontsize=8.0,
        va="top",
    )

    badge_map = {
        "signal": ("SIGNAL", "#1d4ed8"),
        "activated": ("LIVE", "#0284c7"),
        "tp": ("TARGET HIT", "#15803d"),
        "sl": ("SL HIT", "#b91c1c"),
    }
    badge_txt, badge_col = badge_map.get(stage, ("SIGNAL", "#1d4ed8"))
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
    ax.plot(xs, ema_values(closes, 9), color="#f59e0b", linewidth=1.2)
    ax.plot(xs, ema_values(closes, 21), color="#38bdf8", linewidth=1.2)

    all_vals = [c[1] for c in candles] + [c[2] for c in candles] + [entry, sl, tp]
    y_min, y_max = min(all_vals), max(all_vals)
    pad = max((y_max - y_min) * 0.14, scale * 1.5)
    ax.set_ylim(y_min - pad, y_max + pad)
    ax.set_xlim(-0.8, n + 4.2)

    for idx, (o, h, l, c) in enumerate(candles):
        col = "#16a34a" if c >= o else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.1, zorder=2)
        ax.add_patch(Rectangle((idx - 0.30, min(o, c)), 0.60, max(abs(c - o), scale * 0.08), facecolor=col, edgecolor=col, zorder=3))

    # Directional TP (green) & SL (red) boxes anchored at exact entry line
    box_start = max(0, n - 5)
    box_w = (n + 3.6) - box_start
    if side == "LONG":
        ax.add_patch(Rectangle((box_start, entry), box_w, tp - entry, facecolor="#16a34a", edgecolor="#22c55e", alpha=0.20, zorder=1))
        ax.add_patch(Rectangle((box_start, sl), box_w, entry - sl, facecolor="#dc2626", edgecolor="#ef4444", alpha=0.22, zorder=1))
    else:
        ax.add_patch(Rectangle((box_start, tp), box_w, entry - tp, facecolor="#16a34a", edgecolor="#22c55e", alpha=0.20, zorder=1))
        ax.add_patch(Rectangle((box_start, entry), box_w, sl - entry, facecolor="#dc2626", edgecolor="#ef4444", alpha=0.22, zorder=1))

    ax.axhline(entry, color="#e2e8f0", linestyle="--", linewidth=0.9, alpha=0.75)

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
    ax_rsi.set_xlim(-0.8, n + 4.2)
    ax_rsi.tick_params(axis="y", which="both", left=False, right=False, labelleft=False, labelright=False)
    ax_rsi.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
    for spine in ax_rsi.spines.values():
        spine.set_visible(False)

    fig.text(0.84, 0.018, f"RSI {int(round(rsi_vals[-1]))}\nTRUE FLOW FOREX | {tf}", color="#94a3b8", fontsize=7.2)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def _forex_signal_msg(t: dict) -> str:
    s = t["scale"]
    return (
        f"📊 <b>{ticker_it('TRUE FLOW FOREX SIGNAL')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 <b>PAIR NAME ▸</b> <code>{t['pair']}</code>\n"
        f"⏳ <b>TIMEFRAME ▸</b> {t['timeframe']}\n"
        f"📈 <b>POSITION ▸</b> {t['side']}\n"
        f"📍 <b>ENTRY PRICE ▸</b> <code>{fmt_price(t['entry'], s)}</code>\n"
        f"🛑 <b>STOP LOSS ▸</b> <code>{fmt_price(t['sl'], s)}</code>\n"
        f"🎯 <b>PROFIT TARGET ▸</b> <code>{fmt_price(t['tp'], s)}</code>\n"
        f"⚖️ <b>RISK : REWARD ▸</b> {t['rr']}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📝 <b>NOTE ▸</b> STRICT RISK MANAGEMENT IS ESSENTIAL; AVOID OVERTRADING."
    )


def _forex_activated_msg(t: dict) -> str:
    s = t["scale"]
    return (
        f"<b>TRADE ACTIVATED • EXECUTION LIVE 🟢</b>\n\n"
        f"💱 <b>PAIR ▸</b> <code>{t['pair']}</code> ({t['side']} | {t['timeframe']})\n"
        f"📡 <b>BOT STATUS ▸</b> ORDER CONFIRMED ✅\n"
        f"📍 <b>ENTRY LOCKED ▸</b> <code>{fmt_price(t['entry'], s)}</code>\n"
        f"🎯 <b>MISSION ▸</b> TARGETING <code>{fmt_price(t['tp'], s)}</code>\n"
        f"🛡 <b>PROTECTION ▸</b> SL AT <code>{fmt_price(t['sl'], s)}</code>\n\n"
        f"⚡ <i>TRUE FLOW BOT • TRUST THE SETUP</i> ⚡"
    )


def _forex_tp_msg(t: dict) -> str:
    s = t["scale"]
    return (
        f"<b>TARGET ACHIEVED • PROFIT BOOKED ✅</b>\n\n"
        f"💱 <b>PAIR ▸</b> <code>{t['pair']}</code> ({t['side']})\n"
        f"📍 <b>ENTRY ▸</b> <code>{fmt_price(t['entry'], s)}</code> | 🎯 <b>TP ▸</b> <code>{fmt_price(t['tp'], s)}</code>\n"
        f"🏆 <b>RESULT ▸</b> {t['rr']} PROFIT SECURED!\n\n"
        f"⚡ <i>TRUE FLOW BOT • READY FOR NEXT SETUP</i> ⚡"
    )


def _forex_sl_msg(t: dict) -> str:
    s = t["scale"]
    return (
        f"<b>STOP LOSS HIT • RISK PROTECTED 🛑</b>\n\n"
        f"💱 <b>PAIR ▸</b> <code>{t['pair']}</code> ({t['side']})\n"
        f"📍 <b>ENTRY ▸</b> <code>{fmt_price(t['entry'], s)}</code> | 🛑 <b>SL ▸</b> <code>{fmt_price(t['sl'], s)}</code>\n"
        f"📉 <b>RESULT ▸</b> LOSS CAPPED BY SL\n\n"
        f"⚡ <i>STRICT RISK MANAGEMENT APPLIED</i> ⚡"
    )


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"active_trade": None, "last_pair": ""}


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


async def send_chart_and_text(bot: Bot, chat_id: str, photo: bytes, text: str) -> None:
    await bot.send_photo(chat_id=chat_id, photo=photo)
    await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)


async def run_loop(bot: Bot) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("ForexBot running on channel %s", CHANNEL_ID)

    while not stop_event.is_set():
        state = load_state()
        active = state.get("active_trade")

        if not active:
            setup = await asyncio.to_thread(find_forex_setup, state.get("last_pair", ""))
            if setup:
                img = await asyncio.to_thread(make_forex_chart, setup, "signal")
                await send_chart_and_text(bot, CHANNEL_ID, img, _forex_signal_msg(setup))

                # Immediate activation at exact setup entry (fixes 54-min delay & pair/chart mismatch)
                setup["activated"] = True
                state["active_trade"] = setup
                state["last_pair"] = setup["pair"]
                save_state(state)

                act_img = await asyncio.to_thread(make_forex_chart, setup, "activated")
                await send_chart_and_text(bot, CHANNEL_ID, act_img, _forex_activated_msg(setup))
            await asyncio.sleep(SCAN_INTERVAL_SEC)
            continue

        candles = await asyncio.to_thread(fetch_yf_candles, active["ticker"], active["scale"], 40, "5m")
        if not candles:
            await asyncio.sleep(MONITOR_INTERVAL_SEC)
            continue

        latest_high = candles[-1][1]
        latest_low = candles[-1][2]
        side = active["side"]
        tp = float(active["tp"])
        sl = float(active["sl"])

        if side == "LONG":
            if latest_high >= tp:
                img = await asyncio.to_thread(make_forex_chart, active, "tp", candles)
                await send_chart_and_text(bot, CHANNEL_ID, img, _forex_tp_msg(active))
                state["active_trade"] = None
                save_state(state)
            elif latest_low <= sl:
                img = await asyncio.to_thread(make_forex_chart, active, "sl", candles)
                await send_chart_and_text(bot, CHANNEL_ID, img, _forex_sl_msg(active))
                state["active_trade"] = None
                save_state(state)
        else:
            if latest_low <= tp:
                img = await asyncio.to_thread(make_forex_chart, active, "tp", candles)
                await send_chart_and_text(bot, CHANNEL_ID, img, _forex_tp_msg(active))
                state["active_trade"] = None
                save_state(state)
            elif latest_high >= sl:
                img = await asyncio.to_thread(make_forex_chart, active, "sl", candles)
                await send_chart_and_text(bot, CHANNEL_ID, img, _forex_sl_msg(active))
                state["active_trade"] = None
                save_state(state)

        await asyncio.sleep(MONITOR_INTERVAL_SEC)


async def main() -> None:
    if not BOT_TOKEN or not CHANNEL_ID:
        raise RuntimeError("FOREX_BOT_TOKEN or FOREX_CHANNEL_ID missing")
    request = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0)
    bot = Bot(token=BOT_TOKEN, request=request)
    try:
        await run_loop(bot)
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
