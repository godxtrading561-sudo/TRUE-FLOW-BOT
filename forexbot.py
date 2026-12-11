import asyncio
import datetime as dt
import io
import json
import logging
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np
import yfinance as yf
from telegram import Bot
from telegram.request import HTTPXRequest

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("forex_bot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("forex_bot_state.json")

BOT_TOKEN = (
    os.getenv("FOREX_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or ""
).strip()

CHANNEL_ID = (
    os.getenv("FOREX_CHANNEL_ID")
    or os.getenv("CHANNEL_ID")
    or ""
).strip()

FOREX_PAIRS = [
    ("USD/JPY", "USDJPY=X", 3),
    ("EUR/USD", "EURUSD=X", 5),
    ("GBP/USD", "GBPUSD=X", 5),
    ("EUR/JPY", "EURJPY=X", 3),
    ("GBP/JPY", "GBPJPY=X", 3),
    ("AUD/USD", "AUDUSD=X", 5),
]

BOLD_MAP = str.maketrans({
    "0": "𝟬", "1": "𝟭", "2": "𝟮", "3": "𝟯", "4": "𝟰",
    "5": "𝟱", "6": "𝟲", "7": "𝟳", "8": "𝟴", "9": "𝟵",
    ":": ":", ".": ".", "%": "%", "-": "-", "/": "/",
    "A": "𝗔", "B": "𝗕", "C": "𝗖", "D": "𝗗", "E": "𝗘", "F": "𝗙", "G": "𝗚",
    "H": "𝗛", "I": "𝗜", "J": "𝗝", "K": "𝗞", "L": "𝗟", "M": "𝗠", "N": "𝗡",
    "O": "𝗢", "P": "𝗣", "Q": "𝗤", "R": "𝗥", "S": "𝗦", "T": "𝗧", "U": "𝗨",
    "V": "𝗩", "W": "𝗪", "X": "𝗫", "Y": "𝗬", "Z": "𝗭",
    "a": "𝗮", "b": "𝗯", "c": "𝗰", "d": "𝗱", "e": "𝗲", "f": "𝗳", "g": "𝗴",
    "h": "𝗵", "i": "𝗶", "j": "𝗷", "k": "𝗸", "l": "𝗹", "m": "𝗺", "n": "𝗻",
    "o": "𝗼", "p": "𝗽", "q": "𝗾", "r": "𝗿", "s": "𝘀", "t": "𝘁", "u": "𝘂",
    "v": "𝘃", "w": "𝘄", "x": "𝘅", "y": "𝘆", "z": "𝘇",
})


def b(text: str) -> str:
    return text.translate(BOLD_MAP)


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"active_trade": None, "history": []}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def compute_rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    rsi = np.full(len(closes), 50.0, dtype=float)
    if len(closes) <= period:
        return rsi
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_gain = np.mean(gains[:period])
    avg_loss = np.mean(losses[:period])
    for i in range(period, len(closes) - 1):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss == 0:
            rsi[i + 1] = 100.0
        else:
            rs = avg_gain / avg_loss
            rsi[i + 1] = 100.0 - (100.0 / (1.0 + rs))
    return rsi


def fetch_candles(ticker: str) -> list[dict] | None:
    try:
        df = yf.download(tickers=ticker, period="1d", interval="1m", progress=False, auto_adjust=False)
        if df is None or df.empty:
            return None
        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(50)
        if len(df) < 20:
            return None

        rows = []
        for idx, row in df.iterrows():
            ts = idx.to_pydatetime()
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=dt.timezone.utc)
            ist_dt = ts.astimezone(IST)
            rows.append({
                "time_str": ist_dt.strftime("%H:%M"),
                "open": float(row["Open"]),
                "high": float(row["High"]),
                "low": float(row["Low"]),
                "close": float(row["Close"]),
            })
        return rows
    except Exception as exc:
        logger.warning("Forex fetch error for %s: %s", ticker, exc)
        return None


def fmt_price(price: float, decimals: int) -> str:
    return b(f"{price:.{decimals}f}")


def create_distant_limit_order(pair_name: str, ticker: str, decimals: int, candles: list[dict]) -> dict | None:
    """
    Create a pending limit/pullback order ONLY when current price is safely away
    from entry, and entry has not already been touched or passed SL/TP.
    """
    last_c = candles[-1]
    cur_price = last_c["close"]
    highs = np.array([c["high"] for c in candles[-25:]], dtype=float)
    lows = np.array([c["low"] for c in candles[-25:]], dtype=float)

    rng = max(float(np.max(highs) - np.min(lows)), 10 ** (-decimals) * 15)
    # Keep entry away from current market so candle hasn't touched it yet
    pullback_dist = max(rng * 0.16, 10 ** (-decimals) * 12)
    sl_dist = max(rng * 0.14, 10 ** (-decimals) * 10)
    tp_dist = sl_dist * 3.0

    # Choose side based on where price sits in recent range
    mid = (float(np.max(highs)) + float(np.min(lows))) / 2.0
    if cur_price >= mid:
        # LONG on pullback down to entry below current price
        entry_price = round(cur_price - pullback_dist, decimals)
        sl_price = round(entry_price - sl_dist, decimals)
        tp_price = round(entry_price + tp_dist, decimals)
        if entry_price >= cur_price or sl_price >= entry_price or tp_price <= entry_price:
            return None
        return {
            "pair": pair_name,
            "ticker": ticker,
            "decimals": decimals,
            "side": "LONG",
            "entry_price": entry_price,
            "sl_price": sl_price,
            "tp_price": tp_price,
            "status": "PENDING",
            "placed_at": last_c["time_str"],
            "activated_at": None,
        }
    else:
        # SHORT on pullback up to entry above current price
        entry_price = round(cur_price + pullback_dist, decimals)
        sl_price = round(entry_price + sl_dist, decimals)
        tp_price = round(entry_price - tp_dist, decimals)
        if entry_price <= cur_price or sl_price <= entry_price or tp_price >= entry_price:
            return None
        return {
            "pair": pair_name,
            "ticker": ticker,
            "decimals": decimals,
            "side": "SHORT",
            "entry_price": entry_price,
            "sl_price": sl_price,
            "tp_price": tp_price,
            "status": "PENDING",
            "placed_at": last_c["time_str"],
            "activated_at": None,
        }


def fmt_pending_signal_text(order: dict) -> str:
    dec = order["decimals"]
    return (
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 {b('PAIR NAME')} ▸ {b(order['pair'])}\n"
        f"⏳ {b('TIMEFRAME')} ▸ {b('1M')}\n"
        f"📊 {b('POSITION')} ▸ {b(order['side'])}\n"
        f"📍 {b('ENTRY PRICE')} ▸ {fmt_price(order['entry_price'], dec)}\n"
        f"🛑 {b('STOP LOSS')} ▸ {fmt_price(order['sl_price'], dec)}\n"
        f"🎯 {b('PROFIT TARGET')} ▸ {fmt_price(order['tp_price'], dec)}\n"
        f"⚖️ {b('RISK : REWARD')} ▸ {b('1:3')}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📝 {b('NOTE')} ▸ {b('STRICT RISK MANAGEMENT IS ESSENTIAL; AVOID OVERTRADING AND EMOTIONAL ENTRIES')} ⚡"
    )


def fmt_activated_text(order: dict) -> str:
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


def fmt_tp_hit_text(order: dict) -> str:
    dec = order["decimals"]
    return (
        f"✅ {b('TAKE PROFIT HIT • TARGET ACHIEVED')} 🟢\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 {b('PAIR NAME')} ▸ {b(order['pair'])}\n"
        f"📊 {b('POSITION')} ▸ {b(order['side'])}\n"
        f"📍 {b('ENTRY PRICE')} ▸ {fmt_price(order['entry_price'], dec)}\n"
        f"🎯 {b('PROFIT TARGET')} ▸ {fmt_price(order['tp_price'], dec)}\n"
        f"💰 {b('RESULT')} ▸ {b('PROFIT (TP HIT)')} ✅\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💎 {b('TRUE FLOW BOT • DISCIPLINE PAYS')} ⚡"
    )


def fmt_sl_hit_text(order: dict) -> str:
    return (
        f"🛑 {b('STOP LOSS HIT • RISK PROTECTED')} 🔴\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📡 {b('BOT STATUS')} ▸ {b('SL TRIGGERED')}\n"
        f"💰 {b('RESULT')} ▸ {b('LOSS CAPPED BY SL')}\n"
        f"🛡️ {b('SYSTEM')} ▸ {b('TRUE FLOW BOT')}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📝 {b('NOTE')} ▸ {b('STRICT RISK MANAGEMENT IS ESSENTIAL; AVOID OVERTRADING AND EMOTIONAL ENTRIES')} ⚡"
    )


def render_forex_chart_png(
    order: dict,
    candles: list[dict],
    stage: str,
    won: bool | None = None,
) -> bytes:
    view = candles[-34:]
    opens = np.array([c["open"] for c in view], dtype=float)
    highs = np.array([c["high"] for c in view], dtype=float)
    lows = np.array([c["low"] for c in view], dtype=float)
    closes = np.array([c["close"] for c in view], dtype=float)
    times = [c["time_str"] for c in view]
    rsi_vals = compute_rsi(closes, 14)
    rsi_now = int(round(float(rsi_vals[-1])))

    bg = "#0b0e11"
    muted = "#787b86"
    green = "#16a34a"
    red = "#ef4444"

    fig = plt.figure(figsize=(10.5, 5.4), dpi=130, facecolor=bg)
    gs = fig.add_gridspec(2, 1, height_ratios=[4.2, 1.15], hspace=0.08)
    ax = fig.add_subplot(gs[0], facecolor=bg)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg, sharex=ax)

    pair_clean = order["pair"].replace("/", "")
    side_lbl = "BUY" if order["side"] == "LONG" else "SELL"
    ax.text(0.01, 0.96, pair_clean, transform=ax.transAxes, color="#ffffff", fontsize=11, fontweight="bold", va="top")
    ax.text(
        0.01,
        0.88,
        f"{pair_clean} | M1 | {side_lbl} | Entry {order['entry_price']} | {candles[-1]['time_str']} UTC+5:30",
        transform=ax.transAxes,
        color="#b2b5be",
        fontsize=7.6,
        va="top",
    )

    if stage == "PENDING":
        badge_text, b_bg = "SIGNAL", "#1d4ed8"
    elif stage == "ACTIVE":
        badge_text, b_bg = "LIVE", "#1d4ed8"
    else:
        badge_text, b_bg = ("PROFIT", "#15803d") if won else ("LOSS", "#b91c1c")

    ax.add_patch(patches.FancyBboxPatch(
        (0.845, 0.84), 0.14, 0.11,
        boxstyle="round,pad=0.015,rounding_size=0.025",
        transform=ax.transAxes, facecolor=b_bg, edgecolor="none", zorder=10,
    ))
    ax.text(
        0.915, 0.895, badge_text,
        transform=ax.transAxes, color="#ffffff", fontsize=8, fontweight="bold",
        ha="center", va="center", zorder=11,
    )

    xs = np.arange(len(view))
    for i in range(len(view)):
        is_up = closes[i] >= opens[i]
        col = green if is_up else red
        ax.plot([xs[i], xs[i]], [lows[i], highs[i]], color=col, linewidth=1.1, zorder=2)
        body_y = min(opens[i], closes[i])
        body_h = max(abs(closes[i] - opens[i]), (np.max(highs) - np.min(lows)) * 0.004)
        ax.add_patch(patches.Rectangle(
            (xs[i] - 0.32, body_y), 0.64, body_h,
            facecolor=col, edgecolor=col, linewidth=0.8, zorder=3,
        ))
        if stage in ("ACTIVE", "CLOSED") and i == len(view) - 1:
            pad_y = (np.max(highs) - np.min(lows)) * 0.015
            box_col = "#22c55e" if (stage == "ACTIVE" or won) else "#ef4444"
            ax.add_patch(patches.Rectangle(
                (xs[i] - 0.52, body_y - pad_y), 1.04, body_h + 2 * pad_y,
                fill=False, edgecolor=box_col, linewidth=1.6, zorder=5,
            ))

    ax.axhline(order["entry_price"], color="#38bdf8", linestyle="--", linewidth=1.0, alpha=0.85, zorder=4)
    ax.axhline(order["tp_price"], color="#22c55e", linestyle=":", linewidth=1.0, alpha=0.85, zorder=4)
    ax.axhline(order["sl_price"], color="#ef4444", linestyle=":", linewidth=1.0, alpha=0.85, zorder=4)

    all_vals = list(lows) + list(highs) + [order["entry_price"], order["tp_price"], order["sl_price"]]
    y_min, y_max = float(min(all_vals)), float(max(all_vals))
    margin = max((y_max - y_min) * 0.14, 1e-6)
    ax.set_ylim(y_min - margin, y_max + margin * 1.4)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors=muted, labelsize=7.5, length=0)
    ax.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
    for sp in ax.spines.values():
        sp.set_visible(False)

    rsi_colors = [green if rsi_vals[i] >= 50 else red for i in range(len(view))]
    ax_rsi.bar(xs, rsi_vals, width=0.58, color=rsi_colors, alpha=0.92)
    ax_rsi.set_ylim(0, 105)
    ax_rsi.set_yticks([])
    step = max(1, len(view) // 11)
    tick_idx = list(range(0, len(view), step))
    ax_rsi.set_xticks(tick_idx)
    ax_rsi.set_xticklabels([times[i] for i in tick_idx], color=muted, fontsize=7.5)
    ax_rsi.tick_params(axis="x", colors=muted, length=0, pad=4)
    for sp in ax_rsi.spines.values():
        sp.set_visible(False)

    ax_rsi.text(0.01, 0.25, "RSI", transform=ax_rsi.transAxes, color="#60a5fa", fontsize=7.5, fontweight="bold")
    ax_rsi.text(0.99, -0.34, f"RSI {rsi_now}", transform=ax_rsi.transAxes, color="#cbd5e1", fontsize=7.5, ha="right")
    ax_rsi.text(0.99, -0.56, "TRUE FLOW BOT | 1M CHART", transform=ax_rsi.transAxes, color="#94a3b8", fontsize=7.5, ha="right")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg, bbox_inches="tight", pad_inches=0.14)
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()


def candle_touched_entry(order: dict, candle: dict) -> bool:
    entry = float(order["entry_price"])
    low_p = float(candle["low"])
    high_p = float(candle["high"])
    # Touch occurs when candle wick/body reaches entry price
    return low_p <= entry <= high_p


def check_tp_or_sl(order: dict, candle: dict) -> str | None:
    tp = float(order["tp_price"])
    sl = float(order["sl_price"])
    low_p = float(candle["low"])
    high_p = float(candle["high"])

    if order["side"] == "LONG":
        if high_p >= tp:
            return "TP"
        if low_p <= sl:
            return "SL"
    else:
        if low_p <= tp:
            return "TP"
        if high_p >= sl:
            return "SL"
    return None


async def send_photo_safe(bot: Bot, chat_id: str, caption: str, png_bytes: bytes) -> None:
    if not chat_id:
        return
    await bot.send_photo(chat_id=chat_id, photo=io.BytesIO(png_bytes), caption=caption)


async def run_loop(bot: Bot) -> None:
    logger.info("Forex Bot started.")
    state = load_state()
    pair_idx = 0

    while True:
        active = state.get("active_trade")

        # 1) No active order -> scan for a distant limit order setup
        if not active:
            pair_name, ticker, decimals = FOREX_PAIRS[pair_idx % len(FOREX_PAIRS)]
            pair_idx += 1

            candles = fetch_candles(ticker)
            if not candles:
                await asyncio.sleep(10)
                continue

            order = create_distant_limit_order(pair_name, ticker, decimals, candles)
            if not order:
                await asyncio.sleep(8)
                continue

            state["active_trade"] = order
            save_state(state)

            png = render_forex_chart_png(order, candles, stage="PENDING")
            await send_photo_safe(bot, CHANNEL_ID, fmt_pending_signal_text(order), png)
            await asyncio.sleep(10)
            continue

        # 2) Order exists -> monitor candles for entry touch (PENDING) or SL/TP hit (ACTIVE)
        candles = fetch_candles(active["ticker"])
        if not candles:
            await asyncio.sleep(8)
            continue

        last_c = candles[-1]

        if active["status"] == "PENDING":
            if candle_touched_entry(active, last_c):
                active["status"] = "ACTIVE"
                active["activated_at"] = last_c["time_str"]
                state["active_trade"] = active
                save_state(state)

                png = render_forex_chart_png(active, candles, stage="ACTIVE")
                await send_photo_safe(bot, CHANNEL_ID, fmt_activated_text(active), png)

                # If same candle also immediately hit TP or SL, handle right away
                hit = check_tp_or_sl(active, last_c)
                if hit == "TP":
                    res_png = render_forex_chart_png(active, candles, stage="CLOSED", won=True)
                    await send_photo_safe(bot, CHANNEL_ID, fmt_tp_hit_text(active), res_png)
                    state["history"].append({**active, "result": "TP", "closed_at": last_c["time_str"]})
                    state["active_trade"] = None
                    save_state(state)
                elif hit == "SL":
                    res_png = render_forex_chart_png(active, candles, stage="CLOSED", won=False)
                    await send_photo_safe(bot, CHANNEL_ID, fmt_sl_hit_text(active), res_png)
                    state["history"].append({**active, "result": "SL", "closed_at": last_c["time_str"]})
                    state["active_trade"] = None
                    save_state(state)

        elif active["status"] == "ACTIVE":
            hit = check_tp_or_sl(active, last_c)
            if hit == "TP":
                res_png = render_forex_chart_png(active, candles, stage="CLOSED", won=True)
                await send_photo_safe(bot, CHANNEL_ID, fmt_tp_hit_text(active), res_png)
                state["history"].append({**active, "result": "TP", "closed_at": last_c["time_str"]})
                state["active_trade"] = None
                save_state(state)
            elif hit == "SL":
                res_png = render_forex_chart_png(active, candles, stage="CLOSED", won=False)
                await send_photo_safe(bot, CHANNEL_ID, fmt_sl_hit_text(active), res_png)
                state["history"].append({**active, "result": "SL", "closed_at": last_c["time_str"]})
                state["active_trade"] = None
                save_state(state)

        await asyncio.sleep(10)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")
    req = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0)
    bot = Bot(token=BOT_TOKEN, request=req)
    try:
        await run_loop(bot)
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
