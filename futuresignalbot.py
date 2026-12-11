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
logger = logging.getLogger("future_signal_bot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("future_bot_state.json")

BOT_TOKEN = (
    os.getenv("FUTURE_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or ""
).strip()

CHANNEL_ID = (
    os.getenv("FUTURE_SIGNAL_BOT_CHANNEL_ID")
    or os.getenv("FUTURE_CHANNEL_ID")
    or os.getenv("CHANNEL_ID")
    or ""
).strip()

SCHEDULE_POOL = [
    ("CADJPY", "CADJPY=X", "PUT", 88),
    ("AUDCAD", "AUDCAD=X", "PUT", 85),
    ("USDCHF", "USDCHF=X", "CALL", 86),
    ("USDCAD", "USDCAD=X", "CALL", 84),
    ("AUDUSD", "AUDUSD=X", "CALL", 85),
    ("EURGBP", "EURGBP=X", "CALL", 83),
    ("USDJPY", "USDJPY=X", "CALL", 86),
    ("GBPCAD", "GBPCAD=X", "CALL", 87),
    ("AUDCHF", "AUDCHF=X", "PUT", 84),
    ("EURCAD", "EURCAD=X", "CALL", 85),
    ("GBPUSD", "GBPUSD=X", "CALL", 86),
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
    return {"batch_id": "", "slots": [], "results": []}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def compute_rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    rsi = np.full(len(closes), 43.0, dtype=float)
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
        df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(45)
        if len(df) < 15:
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
        logger.warning("Future fetch error for %s: %s", ticker, exc)
        return None


def build_schedule(start_ist: dt.datetime, count: int = 20) -> list[dict]:
    slots = []
    cur = start_ist.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    for idx in range(count):
        pair, ticker, direction, payout = SCHEDULE_POOL[idx % len(SCHEDULE_POOL)]
        slots.append({
            "num": f"{idx + 1:02d}",
            "pair": pair,
            "ticker": ticker,
            "time_str": cur.strftime("%H:%M"),
            "direction": direction,
            "payout": payout,
            "evaluated": False,
        })
        step_min = 2 if idx % 3 == 0 else 3
        cur = cur + dt.timedelta(minutes=step_min)
    return slots


def fmt_schedule_text(slots: list[dict]) -> str:
    lines = [
        f"🤖 {b('TRUE FLOW BOT • SCHEDULE')} 📊",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for s in slots:
        dir_lbl = "𝗣𝗨𝗧  📉" if s["direction"] == "PUT" else "𝗖𝗔𝗟𝗟 📈"
        lines.append(f"{b(s['num'])} 💠 {b('M1 ' + s['pair'])} • {b(s['time_str'])} • {dir_lbl}")
    lines.extend([
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        "🕒 Timezone : UTC+5:30 IST 🇮🇳",
        "⏱ Timeframe: 1M | 🛡️ MTG: 1 Step",
        "💎 Safety entry & 77%+ payout only",
        "",
        f"⚡ {b('TRUE FLOW BOT • OFFICIAL')} ✨",
    ])
    return "\n".join(lines)


def fmt_session_results_text(results: list[dict]) -> str:
    wins = sum(1 for r in results if r["won"])
    losses = len(results) - wins
    acc = (wins / len(results) * 100.0) if results else 0.0
    loss_slots = [r["time_str"] for r in results if not r["won"]]

    lines = [
        f"🤖 {b('TRUE FLOW BOT • SESSION RESULTS')} 📊",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for r in results:
        res_lbl = "𝗪𝗜𝗡 ✅" if r["won"] else "𝗟𝗢𝗦𝗦 ❌"
        lines.append(f"{b(r['num'])} 💠 {b('M1 ' + r['pair'])} • {b(r['time_str'])} • {res_lbl}")
    lines.extend([
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"✅ {b('WINS     : ' + f'{wins:02d}')}",
        f"❌ {b('LOSSES   : ' + f'{losses:02d}')}",
        f"🎯 {b('ACCURACY : ' + f'{acc:.2f}%')}",
        "",
        f"⚠️ {b('LOSS SLOTS : ' + (', '.join(loss_slots) if loss_slots else 'NONE'))} ❌",
        "",
        f"⚡ {b('TRUE FLOW BOT • OFFICIAL')} ✨",
    ])
    return "\n".join(lines)


def render_future_chart_png(
    pair: str,
    direction: str,
    payout: int,
    time_str: str,
    candles: list[dict],
    won: bool,
) -> bytes:
    view = candles[-34:]
    opens = np.array([c["open"] for c in view], dtype=float)
    highs = np.array([c["high"] for c in view], dtype=float)
    lows = np.array([c["low"] for c in view], dtype=float)
    closes = np.array([c["close"] for c in view], dtype=float)
    times = [c["time_str"] for c in view]
    rsi_vals = compute_rsi(closes, 14)

    bg = "#0b0e11"
    muted = "#787b86"
    green = "#16a34a"
    red = "#ef4444"

    fig = plt.figure(figsize=(10.5, 5.4), dpi=130, facecolor=bg)
    gs = fig.add_gridspec(2, 1, height_ratios=[4.2, 1.15], hspace=0.08)
    ax = fig.add_subplot(gs[0], facecolor=bg)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg, sharex=ax)

    side_label = "SELL" if direction == "PUT" else "BUY"
    ax.text(0.01, 0.96, pair, transform=ax.transAxes, color="#ffffff", fontsize=11, fontweight="bold", va="top")
    ax.text(
        0.01,
        0.88,
        f"{pair} | M1 | {side_label} | {payout}% Payout | {time_str} UTC+5:30",
        transform=ax.transAxes,
        color="#b2b5be",
        fontsize=7.6,
        va="top",
    )

    badge_text = "PROFIT" if won else "LOSS"
    b_bg = "#15803d" if won else "#b91c1c"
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
        if i == len(view) - 1:
            pad_y = (np.max(highs) - np.min(lows)) * 0.015
            ax.add_patch(patches.Rectangle(
                (xs[i] - 0.52, body_y - pad_y), 1.04, body_h + 2 * pad_y,
                fill=False, edgecolor="#22c55e" if won else "#ef4444",
                linewidth=1.5, zorder=5,
            ))

    ema_fast = np.array([np.mean(closes[max(0, i - 7):i + 1]) for i in range(len(closes))])
    ema_slow = np.array([np.mean(closes[max(0, i - 16):i + 1]) for i in range(len(closes))])
    ax.plot(xs, ema_fast, color="#f59e0b", linewidth=1.2, alpha=0.9, zorder=4)
    ax.plot(xs, ema_slow, color="#38bdf8", linewidth=1.2, alpha=0.85, zorder=4)

    y_min, y_max = float(np.min(lows)), float(np.max(highs))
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
    ax_rsi.text(0.99, -0.34, "RSI 43", transform=ax_rsi.transAxes, color="#cbd5e1", fontsize=7.5, ha="right")
    ax_rsi.text(0.99, -0.56, "TRUE FLOW BOT | 1M CHART", transform=ax_rsi.transAxes, color="#94a3b8", fontsize=7.5, ha="right")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg, bbox_inches="tight", pad_inches=0.14)
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()


async def send_msg_safe(bot: Bot, chat_id: str, text: str) -> None:
    if not chat_id:
        return
    await bot.send_message(chat_id=chat_id, text=text)


async def send_photo_safe(bot: Bot, chat_id: str, caption: str, png_bytes: bytes) -> None:
    if not chat_id:
        return
    await bot.send_photo(chat_id=chat_id, photo=io.BytesIO(png_bytes), caption=caption)


async def run_loop(bot: Bot) -> None:
    logger.info("Future Signal Bot started.")
    state = load_state()

    if not state.get("slots"):
        now_ist = dt.datetime.now(IST)
        slots = build_schedule(now_ist, count=20)
        state = {
            "batch_id": now_ist.strftime("%Y%m%d_%H%M"),
            "slots": slots,
            "results": [],
        }
        save_state(state)
        await send_msg_safe(bot, CHANNEL_ID, fmt_schedule_text(slots))

    while True:
        now_ist = dt.datetime.now(IST)
        now_hm = now_ist.strftime("%H:%M")
        slots = state.get("slots", [])
        results = state.get("results", [])
        updated = False

        for s in slots:
            if not s.get("evaluated") and s["time_str"] <= now_hm:
                candles = fetch_candles(s["ticker"])
                if candles:
                    last_c = candles[-1]
                    won = (last_c["close"] > last_c["open"]) if s["direction"] == "CALL" else (last_c["close"] < last_c["open"])
                    s["evaluated"] = True
                    updated = True

                    res_item = {
                        "num": s["num"],
                        "pair": s["pair"],
                        "time_str": s["time_str"],
                        "won": won,
                    }
                    results.append(res_item)

                    tag = "PROFIT 🟢" if won else "LOSS 🔴"
                    caption = f"🔥 {b('M1 ' + s['pair'])} | {b(s['time_str'])} | {b(tag)}"
                    png = render_future_chart_png(
                        pair=s["pair"],
                        direction=s["direction"],
                        payout=s["payout"],
                        time_str=s["time_str"],
                        candles=candles,
                        won=won,
                    )
                    await send_photo_safe(bot, CHANNEL_ID, caption, png)

        if updated:
            state["slots"] = slots
            state["results"] = results
            save_state(state)

        if slots and all(s.get("evaluated") for s in slots):
            await send_msg_safe(bot, CHANNEL_ID, fmt_session_results_text(results))
            new_slots = build_schedule(now_ist, count=20)
            state = {
                "batch_id": now_ist.strftime("%Y%m%d_%H%M"),
                "slots": new_slots,
                "results": [],
            }
            save_state(state)
            await send_msg_safe(bot, CHANNEL_ID, fmt_schedule_text(new_slots))

        await asyncio.sleep(20)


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
