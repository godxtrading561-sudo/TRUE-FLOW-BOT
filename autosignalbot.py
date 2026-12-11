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
logger = logging.getLogger("autosignal_bot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("bot_state.json")

BOT_TOKEN = (
    os.getenv("AUTO_SIGNAL_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or ""
).strip()

CHANNEL_ID = (
    os.getenv("AUTO_SIGNAL_BOT_CHANNEL_ID")
    or os.getenv("CHANNEL_ID")
    or ""
).strip()

PAIRS = [
    ("GBP/USD", "GBPUSD=X", 87),
    ("EUR/USD", "EURUSD=X", 85),
    ("USD/JPY", "USDJPY=X", 86),
    ("EUR/JPY", "EURJPY=X", 84),
    ("GBP/JPY", "GBPJPY=X", 85),
    ("AUD/USD", "AUDUSD=X", 83),
    ("AUD/CAD", "AUDCAD=X", 87),
    ("EUR/GBP", "EURGBP=X", 84),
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
    return {"wins": 0, "losses": 0, "last_signal_ts": 0}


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
        df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(45)
        if len(df) < 25:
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
        logger.warning("Fetch error for %s: %s", ticker, exc)
        return None


def analyze_setup(candles: list[dict]) -> str | None:
    closes = np.array([c["close"] for c in candles], dtype=float)
    ema9 = np.convolve(closes, np.ones(9) / 9, mode="valid")
    ema21 = np.convolve(closes, np.ones(21) / 21, mode="valid")
    rsi_arr = compute_rsi(closes, 14)

    last_c = candles[-1]
    prev_c = candles[-2]
    last_rsi = float(rsi_arr[-1])
    e9_now, e9_prev = float(ema9[-1]), float(ema9[-2])
    e21_now, e21_prev = float(ema21[-1]), float(ema21[-2])

    bull_trend = e9_now > e21_now and e9_now >= e9_prev and last_c["close"] > last_c["open"]
    bear_trend = e9_now < e21_now and e9_now <= e9_prev and last_c["close"] < last_c["open"]

    if bull_trend and 50.0 <= last_rsi <= 74.0 and prev_c["close"] >= e21_prev:
        return "CALL"
    if bear_trend and 26.0 <= last_rsi <= 50.0 and prev_c["close"] <= e21_prev:
        return "PUT"
    return None


def render_chart_png(
    pair_name: str,
    direction: str,
    payout: int,
    entry_time_str: str,
    candles: list[dict],
    badge_text: str,
    highlight_last: bool = False,
) -> bytes:
    view = candles[-34:]
    opens = np.array([c["open"] for c in view], dtype=float)
    highs = np.array([c["high"] for c in view], dtype=float)
    lows = np.array([c["low"] for c in view], dtype=float)
    closes = np.array([c["close"] for c in view], dtype=float)
    times = [c["time_str"] for c in view]
    rsi_vals = compute_rsi(closes, 14)
    rsi_now = int(round(float(rsi_vals[-1])))

    ema_fast = np.array([np.mean(closes[max(0, i - 7):i + 1]) for i in range(len(closes))])
    ema_slow = np.array([np.mean(closes[max(0, i - 16):i + 1]) for i in range(len(closes))])

    bg = "#0b0e11"
    fg = "#d1d4dc"
    muted = "#787b86"
    green = "#16a34a"
    red = "#ef4444"

    fig = plt.figure(figsize=(10.5, 5.4), dpi=130, facecolor=bg)
    gs = fig.add_gridspec(2, 1, height_ratios=[4.2, 1.15], hspace=0.08)
    ax = fig.add_subplot(gs[0], facecolor=bg)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg, sharex=ax)

    pair_clean = pair_name.replace("/", "")
    side_label = "BUY" if direction == "CALL" else "SELL"
    ax.text(0.01, 0.96, pair_clean, transform=ax.transAxes, color="#ffffff", fontsize=11, fontweight="bold", va="top")
    ax.text(
        0.01,
        0.88,
        f"{pair_clean} | M1 | {side_label} | {payout}% Payout | {entry_time_str} UTC+5:30",
        transform=ax.transAxes,
        color="#b2b5be",
        fontsize=7.6,
        va="top",
    )

    badge_colors = {
        "SIGNAL": ("#1d4ed8", "#ffffff"),
        "PROFIT": ("#15803d", "#ffffff"),
        "LOSS": ("#b91c1c", "#ffffff"),
    }
    b_bg, b_fg = badge_colors.get(badge_text, ("#1d4ed8", "#ffffff"))
    ax.add_patch(patches.FancyBboxPatch(
        (0.845, 0.84), 0.14, 0.11,
        boxstyle="round,pad=0.015,rounding_size=0.025",
        transform=ax.transAxes, facecolor=b_bg, edgecolor="none", zorder=10,
    ))
    ax.text(
        0.915, 0.895, badge_text,
        transform=ax.transAxes, color=b_fg, fontsize=8, fontweight="bold",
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
        if highlight_last and i == len(view) - 1:
            pad_y = (np.max(highs) - np.min(lows)) * 0.015
            ax.add_patch(patches.Rectangle(
                (xs[i] - 0.52, body_y - pad_y), 1.04, body_h + 2 * pad_y,
                fill=False, edgecolor="#22c55e" if badge_text == "PROFIT" else "#ef4444",
                linewidth=1.5, zorder=5,
            ))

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
    ax_rsi.text(0.99, -0.34, f"RSI {rsi_now}", transform=ax_rsi.transAxes, color="#cbd5e1", fontsize=7.5, ha="right")
    ax_rsi.text(0.99, -0.56, "TRUE FLOW BOT | 1M CHART", transform=ax_rsi.transAxes, color="#94a3b8", fontsize=7.5, ha="right")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg, bbox_inches="tight", pad_inches=0.14)
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()


def fmt_signal_text(pair_name: str, direction: str, entry_time: str, payout: int) -> str:
    dir_badge = "🔴 𝗣𝗨𝗧 [𝗡𝗘𝗫𝗧 𝗖𝗔𝗡𝗗𝗟𝗘]" if direction == "PUT" else "🟢 𝗖𝗔𝗟𝗟 [𝗡𝗘𝗫𝗧 𝗖𝗔𝗡𝗗𝗟𝗘]"
    return (
        f"💎 {b('TRADING SIGNAL')} 💎\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 {b('Pair')}: {b(pair_name)}\n"
        f"🔼 {b('Direction')}: {dir_badge}\n"
        f"🕒 {b('Entry Time')}: {b(entry_time)}\n"
        f"⏳ {b('Expiry')}: {b('1 Min')}\n"
        f"⚡ {b('Payout')}: {b(str(payout))}%\n"
        f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🛡️ {b('STRICT MONEY MANAGEMENT')}"
    )


def fmt_result_text(pair_name: str, direction: str, won: bool, accuracy: float) -> str:
    dir_txt = "🔴 𝗣𝗨𝗧" if direction == "PUT" else "🟢 𝗖𝗔𝗟𝗟"
    acc_str = f"{accuracy:.2f}%"
    if won:
        return (
            f"✅ {b('TRADE RESULT — PROFIT (ITM)')} ✅\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📊 {b('Pair')}: {b(pair_name)}\n"
            f"🔼 {b('Direction')}: {dir_txt}\n"
            f"🟢 {b('Status')}: {b('PROFIT (ITM)')}\n"
            f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}\n"
            f"🎯 {b('Trade Accuracy')}: {b(acc_str)}\n"
            f"━━━━━━━━━━━━━━━━━━━━"
        )
    return (
        f"❌ {b('TRADE RESULT — LOSS (OTM)')} ❌\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 {b('Pair')}: {b(pair_name)}\n"
        f"🔼 {b('Direction')}: {dir_txt}\n"
        f"🔴 {b('Status')}: {b('LOSS (OTM)')}\n"
        f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}\n"
        f"🎯 {b('Trade Accuracy')}: {b(acc_str)}\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )


async def send_photo_safe(bot: Bot, chat_id: str, caption: str, png_bytes: bytes) -> None:
    if not chat_id:
        return
    await bot.send_photo(
        chat_id=chat_id,
        photo=io.BytesIO(png_bytes),
        caption=caption,
    )


async def run_loop(bot: Bot) -> None:
    logger.info("Auto Signal Bot started.")
    state = load_state()
    pair_idx = 0

    while True:
        now_ist = dt.datetime.now(IST)
        pair_name, ticker, payout = PAIRS[pair_idx % len(PAIRS)]
        pair_idx += 1

        candles = fetch_candles(ticker)
        if not candles:
            await asyncio.sleep(15)
            continue

        direction = analyze_setup(candles)
        if not direction:
            await asyncio.sleep(12)
            continue

        next_min = (now_ist + dt.timedelta(minutes=1)).strftime("%H:%M")
        sig_png = render_chart_png(
            pair_name=pair_name,
            direction=direction,
            payout=payout,
            entry_time_str=next_min,
            candles=candles,
            badge_text="SIGNAL",
            highlight_last=False,
        )
        await send_photo_safe(
            bot,
            CHANNEL_ID,
            fmt_signal_text(pair_name, direction, next_min, payout),
            sig_png,
        )

        await asyncio.sleep(62)

        after_candles = fetch_candles(ticker) or candles
        last_c = after_candles[-1]
        won = (last_c["close"] > last_c["open"]) if direction == "CALL" else (last_c["close"] < last_c["open"])

        if won:
            state["wins"] = int(state.get("wins", 0)) + 1
        else:
            state["losses"] = int(state.get("losses", 0)) + 1

        total = int(state["wins"]) + int(state["losses"])
        acc = (int(state["wins"]) / total * 100.0) if total > 0 else 0.0
        save_state(state)

        res_png = render_chart_png(
            pair_name=pair_name,
            direction=direction,
            payout=payout,
            entry_time_str=next_min,
            candles=after_candles,
            badge_text="PROFIT" if won else "LOSS",
            highlight_last=True,
        )
        await send_photo_safe(
            bot,
            CHANNEL_ID,
            fmt_result_text(pair_name, direction, won, acc),
            res_png,
        )

        await asyncio.sleep(25)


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
