import asyncio
import io
import json
import logging
import os
import random
import signal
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
logger = logging.getLogger("futuresignalbot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("future_bot_state.json")

BOT_TOKEN = (
    os.getenv("FUTURE_SIGNAL_BOT_TOKEN", "").strip()
    or os.getenv("BOT_TOKEN", "").strip()
)
CHANNEL_ID = (
    os.getenv("FUTURE_SIGNAL_CHANNEL_ID", "").strip()
    or os.getenv("CHANNEL_ID", "").strip()
)

MIN_PAYOUT = 80
BATCH_SIZE = 5

PAIRS = [
    ("EUR/USD", 88, 1.08450, 0.00010, "EURUSD=X", True),
    ("GBP/USD", 87, 1.26320, 0.00010, "GBPUSD=X", True),
    ("USD/JPY", 86, 154.650, 0.01000, "JPY=X", True),
    ("USD/CHF", 85, 0.88420, 0.00010, "CHF=X", True),
    ("AUD/USD", 84, 0.65480, 0.00010, "AUDUSD=X", True),
    ("USD/CAD", 84, 1.36840, 0.00010, "CAD=X", True),
    ("EUR/JPY", 86, 167.250, 0.01000, "EURJPY=X", True),
    ("GBP/JPY", 85, 195.420, 0.01000, "GBPJPY=X", True),
    ("EUR/USD (OTC)", 91, 1.08450, 0.00010, "EURUSD=X", False),
    ("GBP/USD (OTC)", 90, 1.26320, 0.00010, "GBPUSD=X", False),
    ("USD/JPY (OTC)", 89, 154.650, 0.01000, "JPY=X", False),
    ("USD/CHF (OTC)", 88, 0.88420, 0.00010, "CHF=X", False),
    ("AUD/CHF (OTC)", 86, 0.57920, 0.00010, "AUDCHF=X", False),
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


def get_live_candles(pair: str, count: int = 35):
    _, _, _, scale, ticker, _ = PAIR_MAP[pair]
    yf_real, yf_src = fetch_yf_candles(pair, ticker, scale, count)
    if yf_real:
        return yf_real, f"LIVE ({yf_src})"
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
    prev_o, _, _, prev_c = candles[-2]
    candle_range = max(last_h - last_l, scale * 0.05)
    body_ratio = abs(last_c - last_o) / candle_range

    if body_ratio < 0.35 or candle_range < scale * 0.25 or candle_range > scale * 4.5:
        return None

    if ema_9[-1] > ema_21[-1] > ema_50[-1] and 48.0 <= rsi_val[-1] <= 66.0:
        if last_c > last_o and last_c > prev_c:
            return "CALL"
    if ema_9[-1] < ema_21[-1] < ema_50[-1] and 34.0 <= rsi_val[-1] <= 52.0:
        if last_c < last_o and last_c < prev_c:
            return "PUT"
    return None


def pick_strict_direction(pair_name: str) -> Optional[str]:
    _, payout, _, scale, _, _ = PAIR_MAP[pair_name]
    if payout < MIN_PAYOUT:
        return None
    candles, _ = get_live_candles(pair_name, count=35)
    if not candles:
        return None
    return evaluate_high_confluence_direction(candles, scale)


def make_slot_result_chart(
    pair: str,
    direction: str,
    payout: int,
    entry_time_str: str,
    candles: list[tuple[float, float, float, float]],
    scale: float,
    status: str,
) -> bytes:
    bg_color = "#08090c"
    fig = plt.figure(figsize=(10.0, 5.2), dpi=160, facecolor=bg_color)
    gs = fig.add_gridspec(2, 1, height_ratios=[4.3, 1.15], hspace=0.06)
    ax = fig.add_subplot(gs[0], facecolor=bg_color)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg_color)

    clean_pair = pair.replace(" (OTC)", "").replace("/", "")
    title_label = f"{clean_pair} (OTC)" if "(OTC)" in pair else clean_pair
    ax.text(0.015, 0.955, title_label, transform=ax.transAxes, color="#f1f5f9", fontsize=12, fontweight="bold", va="top")
    dir_txt = "BUY" if direction == "CALL" else "SELL"
    ax.text(
        0.015,
        0.885,
        f"{title_label} | M1 | {dir_txt} | {payout}% Payout | {entry_time_str} UTC+5:30",
        transform=ax.transAxes,
        color="#94a3b8",
        fontsize=8.2,
        va="top",
    )

    badge_txt = "WIN" if status == "WON" else "LOSS"
    badge_col = "#15803d" if status == "WON" else "#b91c1c"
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
    ax.plot(xs, ema_values(closes, 9), color="#f59e0b", linewidth=1.25)
    ax.plot(xs, ema_values(closes, 21), color="#38bdf8", linewidth=1.25)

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

    ho, hh, hl, hc = candles[-1]
    box_col = "#22c55e" if status == "WON" else "#ef4444"
    ax.add_patch(
        Rectangle(
            (n - 1 - 0.42, min(ho, hc, hl) - pad * 0.10),
            0.84,
            max(hh - hl, scale * 0.4) + pad * 0.20,
            facecolor="none",
            edgecolor=box_col,
            linewidth=1.5,
            zorder=5,
        )
    )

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
    ax_rsi.tick_params(axis="y", which="both", left=False, right=False, labelleft=False, labelright=False)
    ax_rsi.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
    for spine in ax_rsi.spines.values():
        spine.set_visible(False)

    fig.text(0.86, 0.018, f"RSI {int(round(rsi_vals[-1]))}\nTRUE FLOW FUTURE | 1M", color="#94a3b8", fontsize=7.2)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def generate_batch_slots(now_dt: datetime, count: int, is_weekend: bool) -> list[dict]:
    eligible = [p for p in ACTIVE_PAIRS if (not is_weekend or "(OTC)" in p[0]) and p[1] >= MIN_PAYOUT]
    if not eligible:
        eligible = ACTIVE_PAIRS
    random.shuffle(eligible)

    slots = []
    cursor = now_dt.replace(second=0, microsecond=0) + timedelta(minutes=2)

    for pair_name, payout, _, _, _, _ in eligible:
        if len(slots) >= count:
            break
        direction = pick_strict_direction(pair_name)
        if not direction:
            continue
        slots.append(
            {
                "time": cursor.strftime("%H:%M"),
                "pair": pair_name,
                "direction": direction,
                "payout": payout,
                "status": "PENDING",
            }
        )
        cursor += timedelta(minutes=2)

    return slots


def fmt_schedule_message(slots: list[dict]) -> str:
    lines = [
        f"🔮 <b>{ticker_it('TRUE FLOW FUTURE SCHEDULE')}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "⏱ <b>Timeframe:</b> 1 Minute (M1) | IST (UTC+5:30)",
        "",
    ]
    for s in slots:
        dir_icon = "🟢 BUY" if s["direction"] == "CALL" else "🔴 SELL"
        lines.append(f"🕒 <code>{s['time']}</code> ▸ <b>{s['pair']}</b> ▸ {dir_icon} ({s['payout']}%)")
    lines.extend(
        [
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            "🛡 <i>Re-verified right before entry; stale/against-trend slots auto-skipped.</i>",
        ]
    )
    return "\n".join(lines)


def fmt_slot_result_caption(pair: str, slot_time: str, direction: str, status: str) -> str:
    res = "✅ WIN" if status == "WON" else "❌ LOSS"
    return (
        f"📌 <b>{ticker_it('FUTURE SLOT RESULT')}</b>\n"
        f"💱 <b>Pair:</b> <code>{pair}</code>\n"
        f"🕒 <b>Time:</b> <code>{slot_time} IST</code>\n"
        f"📊 <b>Direction:</b> {'BUY' if direction == 'CALL' else 'SELL'}\n"
        f"🏁 <b>Result:</b> <b>{res}</b>"
    )


def load_state() -> dict:
    base = {
        "date": datetime.now(IST).strftime("%Y-%m-%d"),
        "slots": [],
        "current_slot_idx": 0,
        "schedule_posted": False,
        "total_sent": 0,
        "total_won": 0,
        "total_lost": 0,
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
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


async def send_to_channel(bot: Bot, chat_id: str, text: str, photo: Optional[bytes] = None) -> None:
    if not chat_id:
        return
    for attempt in range(3):
        try:
            if photo:
                await bot.send_photo(chat_id=chat_id, photo=photo, caption=text, parse_mode=ParseMode.HTML)
            else:
                await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)
            return
        except TelegramError as exc:
            logger.warning("FutureBot send attempt %d failed: %s", attempt + 1, exc)
            await asyncio.sleep(1.5)


async def run_loop(bot: Bot) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("FutureSignalBot started on channel %s", CHANNEL_ID)

    while not stop_event.is_set():
        state = load_state()
        now = datetime.now(IST)
        if now.hour < 6 or now.hour >= 22:
            await asyncio.sleep(20)
            continue

        is_weekend = now.weekday() >= 5
        slots = state.get("slots") or []
        idx = int(state.get("current_slot_idx", 0))

        if not slots or idx >= len(slots):
            new_slots = await asyncio.to_thread(generate_batch_slots, now, BATCH_SIZE, is_weekend)
            if not new_slots:
                await asyncio.sleep(20)
                continue
            state["slots"] = new_slots
            state["current_slot_idx"] = 0
            state["schedule_posted"] = False
            save_state(state)
            slots = new_slots
            idx = 0

        if not state.get("schedule_posted", False):
            await send_to_channel(bot, CHANNEL_ID, fmt_schedule_message(slots))
            state["schedule_posted"] = True
            save_state(state)

        slot = slots[idx]
        hh, mm = map(int, slot["time"].split(":"))
        entry_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)

        if (now - entry_dt).total_seconds() > 20:
            slot["status"] = "SKIPPED"
            state["current_slot_idx"] = idx + 1
            save_state(state)
            continue

        while not stop_event.is_set():
            curr = datetime.now(IST)
            if curr >= entry_dt:
                break
            await asyncio.sleep(1.0)

        if stop_event.is_set():
            break

        # Re-verify trend right at entry time so reversals don't cause blind losses
        pair_name = slot["pair"]
        _, payout, _, scale, _, _ = PAIR_MAP[pair_name]
        live_dir = await asyncio.to_thread(pick_strict_direction, pair_name)
        if live_dir != slot["direction"]:
            slot["status"] = "SKIPPED"
            state["current_slot_idx"] = idx + 1
            save_state(state)
            await send_to_channel(
                bot,
                CHANNEL_ID,
                f"⚠️ <b>SKIPPED ({slot['time']} • {pair_name}):</b> Trend shifted before entry—trade cancelled to protect capital.",
            )
            continue

        while not stop_event.is_set():
            curr = datetime.now(IST)
            if (curr - entry_dt).total_seconds() >= 62:
                break
            await asyncio.sleep(1.0)

        if stop_event.is_set():
            break

        candles, _ = await asyncio.to_thread(get_live_candles, pair_name, 35)
        if not candles:
            slot["status"] = "SKIPPED"
            state["current_slot_idx"] = idx + 1
            save_state(state)
            continue

        res_o, _, _, res_c = candles[-1]
        won = (res_c > res_o) if slot["direction"] == "CALL" else (res_c < res_o)
        status = "WON" if won else "LOST"
        slot["status"] = status

        chart_buf = await asyncio.to_thread(
            make_slot_result_chart,
            pair_name,
            slot["direction"],
            payout,
            slot["time"],
            candles,
            scale,
            status,
        )
        await send_to_channel(
            bot,
            CHANNEL_ID,
            fmt_slot_result_caption(pair_name, slot["time"], slot["direction"], status),
            chart_buf,
        )

        state["current_slot_idx"] = idx + 1
        state["total_sent"] = int(state.get("total_sent", 0)) + 1
        if won:
            state["total_won"] = int(state.get("total_won", 0)) + 1
        else:
            state["total_lost"] = int(state.get("total_lost", 0)) + 1
        save_state(state)
        await asyncio.sleep(5)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("FUTURE_SIGNAL_BOT_TOKEN / BOT_TOKEN missing")
    request = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0)
    bot = Bot(token=BOT_TOKEN, request=request)
    try:
        await run_loop(bot)
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
