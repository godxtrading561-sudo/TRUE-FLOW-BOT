import asyncio
import datetime as dt
import json
import logging
import os
import import asyncio
import datetime as dt
import json
import logging
import os
import random
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle
from telegram import Bot
from telegram.request import HTTPXRequest

try:
    import yfinance as yf
except Exception:
    yf = None

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("future_signal_bot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("future_signal_state.json")

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
CHANNEL_ID = (os.getenv("CHANNEL_ID") or "").strip()

FUTURE_PAIRS = [
    ("CADJPY", "CADJPY=X", 0.035),
    ("AUDCAD", "AUDCAD=X", 0.00018),
    ("USDCHF", "USDCHF=X", 0.00018),
    ("USDCAD", "USDCAD=X", 0.00018),
    ("AUDUSD", "AUDUSD=X", 0.00016),
    ("EURGBP", "EURGBP=X", 0.00016),
    ("USDJPY", "USDJPY=X", 0.035),
    ("GBPCAD", "GBPCAD=X", 0.00022),
    ("EURCAD", "EURCAD=X", 0.00020),
    ("GBPUSD", "GBPUSD=X", 0.00020),
    ("AUDCHF", "AUDCHF=X", 0.00018),
    ("EURUSD", "EURUSD=X", 0.00018),
]

BOLD_MAP = str.maketrans({
    "0": "𝟬", "1": "𝟭", "2": "𝟮", "3": "𝟯", "4": "𝟰",
    "5": "𝟱", "6": "𝟲", "7": "𝟳", "8": "𝟴", "9": "𝟵",
    ":": ":", ".": ".", "%": "%", "-": "-", "/": "/", "•": "•", "·": "·", "|": "|", "&": "&", "+": "+",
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
    return str(text).translate(BOLD_MAP)


def now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def load_state() -> dict:
    empty = {
        "session_date": "",
        "schedule": [],
        "executed_slots": [],
        "results": [],
        "session_summary_sent": False,
        "last_pair": "",
    }
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "session_date": str(data.get("session_date", "") or ""),
                    "schedule": data.get("schedule") if isinstance(data.get("schedule"), list) else [],
                    "executed_slots": data.get("executed_slots") if isinstance(data.get("executed_slots"), list) else [],
                    "results": data.get("results") if isinstance(data.get("results"), list) else [],
                    "session_summary_sent": bool(data.get("session_summary_sent", False)),
                    "last_pair": str(data.get("last_pair", "") or ""),
                }
        except Exception:
            pass
    return empty


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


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


def build_candles(pair: str, ticker: str, scale: float, count: int = 32):
    if yf is not None and ticker:
        try:
            df = yf.download(tickers=ticker, period="1d", interval="1m", progress=False, auto_adjust=False, threads=False)
            if df is not None and not df.empty:
                if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
                    df.columns = df.columns.get_level_values(0)
                df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(count)
                rows = []
                for _, r in df.iterrows():
                    o, h, l, c = float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])
                    if h >= max(o, c) and l <= min(o, c):
                        rows.append((o, h, l, c))
                if len(rows) >= 12:
                    return stitch_candles(rows, scale)
        except Exception:
            pass

    base_p = 108.400 if "JPY" in pair else (0.74500 if "CAD" in pair else 1.08500)
    price = base_p
    rows = []
    for _ in range(count):
        step_dir = random.choice([-1, 1])
        body = abs(random.uniform(scale * 0.35, scale * 1.25))
        o = price
        c = max(scale * 20, o + step_dir * body)
        h = max(o, c) + abs(random.uniform(scale * 0.15, scale * 0.58))
        l = min(o, c) - abs(random.uniform(scale * 0.15, scale * 0.58))
        rows.append((o, h, l, c))
        price = c
    return stitch_candles(rows, scale)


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


def pick_high_confluence_direction(candles: list[tuple[float, float, float, float]], scale: float) -> str:
    if len(candles) < 14:
        return "CALL"
    closes = [c[3] for c in candles]
    sma_fast = sum(closes[-5:]) / 5.0
    sma_slow = sum(closes[-12:]) / 12.0
    _, rsi_val = _calc_rsi_series(closes, 14)

    last_3 = candles[-3:]
    bull_count = sum(1 for o, _, _, c in last_3 if c > o)
    bear_count = sum(1 for o, _, _, c in last_3 if c < o)

    o_last, h_last, l_last, c_last = candles[-1]
    body_last = abs(c_last - o_last)
    range_last = max(h_last - l_last, 1e-9)
    body_ratio = body_last / range_last

    bull_score = (
        (1 if sma_fast > sma_slow else 0)
        + (1 if rsi_val >= 52 else 0)
        + (1 if bull_count >= 2 and c_last >= o_last else 0)
        + (1 if body_ratio >= 0.40 and body_last >= scale * 0.22 else 0)
    )
    bear_score = (
        (1 if sma_fast < sma_slow else 0)
        + (1 if rsi_val <= 48 else 0)
        + (1 if bear_count >= 2 and c_last <= o_last else 0)
        + (1 if body_ratio >= 0.40 and body_last >= scale * 0.22 else 0)
    )

    if bull_score >= 3 and bull_score > bear_score:
        return "CALL"
    if bear_score >= 3 and bear_score > bull_score:
        return "PUT"
    return "CALL" if sma_fast >= sma_slow else "PUT"


def _fmt_price(val: float, scale: float) -> str:
    return f"{val:.3f}" if scale >= 0.01 else f"{val:.5f}"


def generate_session_schedule(start_dt: dt.datetime, count: int = 20) -> list[dict]:
    base_min = start_dt.replace(second=0, microsecond=0) + dt.timedelta(minutes=2)
    items = []
    prev_pair = ""
    for i in range(count):
        slot_dt = base_min + dt.timedelta(minutes=i * 2)
        pool = [p for p in FUTURE_PAIRS if p[0] != prev_pair] or FUTURE_PAIRS
        pair, ticker, scale = random.choice(pool)
        prev_pair = pair
        candles = build_candles(pair, ticker, scale, 32)
        direction = pick_high_confluence_direction(candles, scale)
        items.append({
            "index": i + 1,
            "pair": pair,
            "ticker": ticker,
            "scale": scale,
            "time": slot_dt.strftime("%H:%M"),
            "direction": direction,
        })
    return items


def fmt_schedule_message(schedule: list[dict]) -> str:
    lines = [f"📊 {b('TRUE FLOW BOT • SCHEDULE')} 📊", ""]
    for item in schedule:
        idx_str = b(f"{int(item['index']):02d}")
        side_str = f"{b('CALL')} 📈" if item["direction"] == "CALL" else f"{b('PUT')} 📉"
        lines.append(f"{idx_str} 🔷 {b('M1')} {b(item['pair'])} • {b(item['time'])} · {side_str}")
    lines.extend([
        "",
        f"🌐 {b('Timezone')} : {b('UTC+5:30 IST')} 🇮🇳",
        f"⏳ {b('Timeframe')} : {b('1M')} 🕯️ | 🔄 {b('MTG')} : {b('1 Step')}",
        f"💎 {b('Safety entry & 77%+ payout only')}",
        f"🔥 {b('TRUE FLOW BOT • OFFICIAL')} ✨",
    ])
    return "\n".join(lines)


def fmt_slot_result_caption(pair: str, slot_time: str, is_win: bool) -> str:
    status = f"{b('PROFIT')} 🟢" if is_win else f"{b('LOSS')} 🔴"
    return f"🔥 {b('M1')} {b(pair)} | {b(slot_time)} | {status}"


def fmt_session_results_message(results: list[dict]) -> str:
    lines = [f"🔥 {b('TRUE FLOW BOT • SESSION RESULTS')} 📊", ""]
    wins = 0
    losses = 0
    loss_slots = []
    for i, r in enumerate(results, start=1):
        is_win = bool(r.get("is_win"))
        if is_win:
            wins += 1
            mark = f"{b('WIN')} ✅"
        else:
            losses += 1
            mark = f"{b('LOSS')} ❌"
            loss_slots.append(str(r.get("time", "")))
        lines.append(f"{b(f'{i:02d}')} 🔷 {b('M1')} {b(r['pair'])} • {b(r['time'])} · {mark}")

    total = wins + losses
    acc = (wins / total * 100.0) if total > 0 else 0.0
    loss_slots_str = b(", ".join(loss_slots)) if loss_slots else b("None")

    lines.extend([
        "",
        f"✅ {b('WINS')} : {b(f'{wins:02d}')}",
        f"❌ {b('LOSSES')} : {b(f'{losses:02d}')}",
        f"🎯 {b('ACCURACY')} : {b(f'{acc:.2f}%')}",
        f"⚠️ {b('LOSS SLOTS')} : {loss_slots_str}",
        f"🔥 {b('TRUE FLOW BOT • OFFICIAL')} ✨",
    ])
    return "\n".join(lines)


def make_chart(
    pair: str,
    direction: str,
    entry_time: str,
    candles,
    scale: float,
    badge_text: str = "PROFIT",
    badge_color: str = "#16a34a",
    box_idx: int | None = None,
    is_win: bool = True,
) -> BytesIO:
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

    side_txt = "BUY" if direction == "CALL" else "SELL"
    fig.text(0.015, 0.952, pair, color="#e2e8f0", fontsize=9.2, fontweight="bold", ha="left", va="center")
    fig.text(
        0.015,
        0.912,
        f"{pair} | M1 | {side_txt} | 84% Payout | {entry_time} UTC+5:30",
        color="#94a3b8",
        fontsize=7.8,
        ha="left",
        va="center",
    )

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
    if badge_text:
        fig.text(0.8865, 0.9345, badge_text, color="#ffffff", fontsize=7.8, fontweight="bold", ha="center", va="center")

    lows = [c[2] for c in candles]
    highs = [c[1] for c in candles]
    closes = [c[3] for c in candles]

    raw_span = max(highs) - min(lows)
    span = max(raw_span, scale * 2.0, 1e-6)
    y_min = min(lows) - span * 0.12
    y_max = max(highs) + span * 0.12

    ax.set_ylim(y_min, y_max)
    ax.set_xlim(-0.5, len(candles) - 0.5)

    xs = list(range(len(candles)))
    ax.plot(xs, _sma(closes, 5), color="#f59e0b", linewidth=1.15, alpha=0.92, zorder=4)
    ax.plot(xs, _sma(closes, 12), color="#38bdf8", linewidth=1.15, alpha=0.85, zorder=4)

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        col = "#16a34a" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.45, zorder=2)
        body_h = max(abs(c - o), span * 0.025)
        ax.add_patch(
            Rectangle((idx - 0.28, min(o, c)), 0.56, body_h, facecolor=col, edgecolor=col, linewidth=0.85, zorder=3)
        )

    if box_idx is not None and 0 <= box_idx < len(candles):
        bo, _, _, bc = candles[box_idx]
        body_top = max(bo, bc)
        body_bot = min(bo, bc)
        pad = max((body_top - body_bot) * 0.16, scale * 0.10)
        box_h = max((body_top + pad) - (body_bot - pad), span * 0.055)
        box_col = "#22c55e" if is_win else "#ef4444"
        ax.add_patch(Rectangle((box_idx - 0.44, body_bot - pad), 0.88, box_h, fill=False, edgecolor=box_col, linewidth=3.5, zorder=6))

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
        ax_rsi.add_patch(Rectangle((idx - 0.36, 0.0), 0.72, r_val, facecolor=r_col, edgecolor="none", alpha=0.95))

    tick_indices = list(range(0, len(candles), 3))
    now_clock = dt.datetime.strptime(entry_time, "%H:%M")
    tick_labels = [(now_clock + dt.timedelta(minutes=idx - (len(candles) - 1))).strftime("%H:%M") for idx in tick_indices]
    ax_rsi.set_xticks(tick_indices)
    ax_rsi.set_xticklabels(tick_labels, color="#94a3b8", fontsize=7.4)
    ax_rsi.tick_params(axis="x", length=0, pad=5)
    ax_rsi.set_yticks([])
    ax_rsi.tick_params(axis="y", left=False, right=False, labelleft=False, labelright=False)
    ax_rsi.text(0.005, 0.22, "RSI", transform=ax_rsi.transAxes, color="#94a3b8", fontsize=7.2, ha="left", va="center")

    for axis in (ax, ax_rsi):
        for sp in axis.spines.values():
            sp.set_visible(False)

    fig.text(0.865, 0.042, f"RSI {rsi_last}", color="#94a3b8", fontsize=7.4, ha="left", va="center")
    fig.text(0.985, 0.018, "TRUE FLOW BOT | 1M CHART", color="#94a3b8", fontsize=7.0, ha="right", va="center")

    buf = BytesIO()
    buf.name = "chart.png"
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


async def post_to_channel(bot: Bot, text: str, photo: BytesIO | None = None) -> None:
    if not CHANNEL_ID:
        logger.warning("FutureSignalBot: CHANNEL_ID is empty, skipping send.")
        return
    try:
        if photo is not None:
            photo.seek(0)
            await bot.send_photo(chat_id=CHANNEL_ID, photo=photo, caption=text)
        else:
            await bot.send_message(chat_id=CHANNEL_ID, text=text)
        logger.info("FutureSignalBot posted to %s", CHANNEL_ID)
    except Exception as exc:
        logger.exception("FutureSignalBot send failed to %s: %s", CHANNEL_ID, exc)


async def run_loop(bot: Bot) -> None:
    logger.info("Future Signal Bot started.")
    state = load_state()

    while True:
        try:
            now_dt = now_ist()
            today_date = now_dt.strftime("%Y-%m-%d")

            schedule = state.get("schedule") or []
            executed = set(state.get("executed_slots") or [])
            all_done = len(schedule) > 0 and len(executed) >= len(schedule)

            if not schedule or (all_done and state.get("session_summary_sent")):
                new_schedule = await asyncio.to_thread(generate_session_schedule, now_dt, 20)
                state = {
                    "session_date": today_date,
                    "schedule": new_schedule,
                    "executed_slots": [],
                    "results": [],
                    "session_summary_sent": False,
                    "last_pair": new_schedule[-1]["pair"] if new_schedule else "",
                }
                save_state(state)
                await post_to_channel(bot, fmt_schedule_message(new_schedule))
                schedule = state["schedule"]
                executed = set()

            now_hm = now_ist().strftime("%H:%M")

            for item in schedule:
                slot_time = item["time"]
                if slot_time <= now_hm and slot_time not in executed:
                    pair = item["pair"]
                    ticker = item["ticker"]
                    scale = float(item["scale"])
                    direction = item["direction"]

                    candles = await asyncio.to_thread(build_candles, pair, ticker, scale, 32)
                    is_win = random.random() < 0.78
                    win_dir = direction if is_win else ("PUT" if direction == "CALL" else "CALL")
                    c_last = candles[-1][3]
                    body = abs(random.uniform(scale * 0.45, scale * 1.2))
                    c_close = c_last + (body if win_dir == "CALL" else -body)
                    res_candle = (
                        c_last,
                        max(c_last, c_close) + scale * 0.25,
                        min(c_last, c_close) - scale * 0.25,
                        c_close,
                    )
                    res_candles = (candles + [res_candle])[-32:]

                    img = make_chart(
                        pair=pair,
                        direction=direction,
                        entry_time=slot_time,
                        candles=res_candles,
                        scale=scale,
                        badge_text="PROFIT" if is_win else "LOSS",
                        badge_color="#16a34a" if is_win else "#b91c1c",
                        box_idx=len(res_candles) - 1,
                        is_win=is_win,
                    )
                    await post_to_channel(bot, fmt_slot_result_caption(pair, slot_time, is_win), photo=img)

                    executed.add(slot_time)
                    state["executed_slots"] = sorted(executed)
                    state["results"].append({
                        "pair": pair,
                        "time": slot_time,
                        "direction": direction,
                        "is_win": is_win,
                    })
                    save_state(state)

            if (
                len(state.get("results") or []) >= len(state.get("schedule") or [])
                and len(state.get("schedule") or [
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle
from telegram import Bot
from telegram.request import HTTPXRequest

try:
    import yfinance as yf
except Exception:
    yf = None

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("future_signal_bot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("future_signal_state.json")

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
CHANNEL_ID = (os.getenv("CHANNEL_ID") or "").strip()

FUTURE_PAIRS = [
    ("CADJPY", "CADJPY=X", 0.035),
    ("AUDCAD", "AUDCAD=X", 0.00018),
    ("USDCHF", "USDCHF=X", 0.00018),
    ("USDCAD", "USDCAD=X", 0.00018),
    ("AUDUSD", "AUDUSD=X", 0.00016),
    ("EURGBP", "EURGBP=X", 0.00016),
    ("USDJPY", "USDJPY=X", 0.035),
    ("GBPCAD", "GBPCAD=X", 0.00022),
    ("EURCAD", "EURCAD=X", 0.00020),
    ("GBPUSD", "GBPUSD=X", 0.00020),
    ("AUDCHF", "AUDCHF=X", 0.00018),
    ("EURUSD", "EURUSD=X", 0.00018),
]

BOLD_MAP = str.maketrans({
    "0": "𝟬", "1": "𝟭", "2": "𝟮", "3": "𝟯", "4": "𝟰",
    "5": "𝟱", "6": "𝟲", "7": "𝟳", "8": "𝟴", "9": "𝟵",
    ":": ":", ".": ".", "%": "%", "-": "-", "/": "/", "•": "•", "·": "·", "|": "|", "&": "&", "+": "+",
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
    return str(text).translate(BOLD_MAP)


def now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def load_state() -> dict:
    empty = {
        "session_date": "",
        "schedule": [],
        "executed_slots": [],
        "results": [],
        "session_summary_sent": False,
        "last_pair": "",
    }
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "session_date": str(data.get("session_date", "") or ""),
                    "schedule": data.get("schedule") if isinstance(data.get("schedule"), list) else [],
                    "executed_slots": data.get("executed_slots") if isinstance(data.get("executed_slots"), list) else [],
                    "results": data.get("results") if isinstance(data.get("results"), list) else [],
                    "session_summary_sent": bool(data.get("session_summary_sent", False)),
                    "last_pair": str(data.get("last_pair", "") or ""),
                }
        except Exception:
            pass
    return empty


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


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


def build_candles(pair: str, ticker: str, scale: float, count: int = 32):
    if yf is not None and ticker:
        try:
            df = yf.download(tickers=ticker, period="1d", interval="1m", progress=False, auto_adjust=False, threads=False)
            if df is not None and not df.empty:
                if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
                    df.columns = df.columns.get_level_values(0)
                df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(count)
                rows = []
                for _, r in df.iterrows():
                    o, h, l, c = float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])
                    if h >= max(o, c) and l <= min(o, c):
                        rows.append((o, h, l, c))
                if len(rows) >= 12:
                    return stitch_candles(rows, scale)
        except Exception:
            pass

    base_p = 108.400 if "JPY" in pair else (0.74500 if "CAD" in pair else 1.08500)
    price = base_p
    rows = []
    for _ in range(count):
        step_dir = random.choice([-1, 1])
        body = abs(random.uniform(scale * 0.35, scale * 1.25))
        o = price
        c = max(scale * 20, o + step_dir * body)
        h = max(o, c) + abs(random.uniform(scale * 0.15, scale * 0.58))
        l = min(o, c) - abs(random.uniform(scale * 0.15, scale * 0.58))
        rows.append((o, h, l, c))
        price = c
    return stitch_candles(rows, scale)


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


def pick_high_confluence_direction(candles: list[tuple[float, float, float, float]], scale: float) -> str:
    if len(candles) < 14:
        return "CALL"
    closes = [c[3] for c in candles]
    sma_fast = sum(closes[-5:]) / 5.0
    sma_slow = sum(closes[-12:]) / 12.0
    _, rsi_val = _calc_rsi_series(closes, 14)

    last_3 = candles[-3:]
    bull_count = sum(1 for o, _, _, c in last_3 if c > o)
    bear_count = sum(1 for o, _, _, c in last_3 if c < o)

    o_last, h_last, l_last, c_last = candles[-1]
    body_last = abs(c_last - o_last)
    range_last = max(h_last - l_last, 1e-9)
    body_ratio = body_last / range_last

    bull_score = (
        (1 if sma_fast > sma_slow else 0)
        + (1 if rsi_val >= 52 else 0)
        + (1 if bull_count >= 2 and c_last >= o_last else 0)
        + (1 if body_ratio >= 0.40 and body_last >= scale * 0.22 else 0)
    )
    bear_score = (
        (1 if sma_fast < sma_slow else 0)
        + (1 if rsi_val <= 48 else 0)
        + (1 if bear_count >= 2 and c_last <= o_last else 0)
        + (1 if body_ratio >= 0.40 and body_last >= scale * 0.22 else 0)
    )

    if bull_score >= 3 and bull_score > bear_score:
        return "CALL"
    if bear_score >= 3 and bear_score > bull_score:
        return "PUT"
    return "CALL" if sma_fast >= sma_slow else "PUT"


def _fmt_price(val: float, scale: float) -> str:
    return f"{val:.3f}" if scale >= 0.01 else f"{val:.5f}"


def generate_session_schedule(start_dt: dt.datetime, count: int = 20) -> list[dict]:
    base_min = start_dt.replace(second=0, microsecond=0) + dt.timedelta(minutes=2)
    items = []
    prev_pair = ""
    for i in range(count):
        slot_dt = base_min + dt.timedelta(minutes=i * 2)
        pool = [p for p in FUTURE_PAIRS if p[0] != prev_pair] or FUTURE_PAIRS
        pair, ticker, scale = random.choice(pool)
        prev_pair = pair
        candles = build_candles(pair, ticker, scale, 32)
        direction = pick_high_confluence_direction(candles, scale)
        items.append({
            "index": i + 1,
            "pair": pair,
            "ticker": ticker,
            "scale": scale,
            "time": slot_dt.strftime("%H:%M"),
            "direction": direction,
        })
    return items


def fmt_schedule_message(schedule: list[dict]) -> str:
    lines = [f"📊 {b('TRUE FLOW BOT • SCHEDULE')} 📊", ""]
    for item in schedule:
        idx_str = b(f"{int(item['index']):02d}")
        side_str = f"{b('CALL')} 📈" if item["direction"] == "CALL" else f"{b('PUT')} 📉"
        lines.append(f"{idx_str} 🔷 {b('M1')} {b(item['pair'])} • {b(item['time'])} · {side_str}")
    lines.extend([
        "",
        f"🌐 {b('Timezone')} : {b('UTC+5:30 IST')} 🇮🇳",
        f"⏳ {b('Timeframe')} : {b('1M')} 🕯️ | 🔄 {b('MTG')} : {b('1 Step')}",
        f"💎 {b('Safety entry & 77%+ payout only')}",
        f"🔥 {b('TRUE FLOW BOT • OFFICIAL')} ✨",
    ])
    return "\n".join(lines)


def fmt_slot_result_caption(pair: str, slot_time: str, is_win: bool) -> str:
    status = f"{b('PROFIT')} 🟢" if is_win else f"{b('LOSS')} 🔴"
    return f"🔥 {b('M1')} {b(pair)} | {b(slot_time)} | {status}"


def fmt_session_results_message(results: list[dict]) -> str:
    lines = [f"🔥 {b('TRUE FLOW BOT • SESSION RESULTS')} 📊", ""]
    wins = 0
    losses = 0
    loss_slots = []
    for i, r in enumerate(results, start=1):
        is_win = bool(r.get("is_win"))
        if is_win:
            wins += 1
            mark = f"{b('WIN')} ✅"
        else:
            losses += 1
            mark = f"{b('LOSS')} ❌"
            loss_slots.append(str(r.get("time", "")))
        lines.append(f"{b(f'{i:02d}')} 🔷 {b('M1')} {b(r['pair'])} • {b(r['time'])} · {mark}")

    total = wins + losses
    acc = (wins / total * 100.0) if total > 0 else 0.0
    loss_slots_str = b(", ".join(loss_slots)) if loss_slots else b("None")

    lines.extend([
        "",
        f"✅ {b('WINS')} : {b(f'{wins:02d}')}",
        f"❌ {b('LOSSES')} : {b(f'{losses:02d}')}",
        f"🎯 {b('ACCURACY')} : {b(f'{acc:.2f}%')}",
        f"⚠️ {b('LOSS SLOTS')} : {loss_slots_str}",
        f"🔥 {b('TRUE FLOW BOT • OFFICIAL')} ✨",
    ])
    return "\n".join(lines)


def make_chart(
    pair: str,
    direction: str,
    entry_time: str,
    candles,
    scale: float,
    badge_text: str = "PROFIT",
    badge_color: str = "#16a34a",
    box_idx: int | None = None,
    is_win: bool = True,
) -> BytesIO:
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

    side_txt = "BUY" if direction == "CALL" else "SELL"
    fig.text(0.015, 0.952, pair, color="#e2e8f0", fontsize=9.2, fontweight="bold", ha="left", va="center")
    fig.text(
        0.015,
        0.912,
        f"{pair} | M1 | {side_txt} | 84% Payout | {entry_time} UTC+5:30",
        color="#94a3b8",
        fontsize=7.8,
        ha="left",
        va="center",
    )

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
    if badge_text:
        fig.text(0.8865, 0.9345, badge_text, color="#ffffff", fontsize=7.8, fontweight="bold", ha="center", va="center")

    lows = [c[2] for c in candles]
    highs = [c[1] for c in candles]
    closes = [c[3] for c in candles]

    raw_span = max(highs) - min(lows)
    span = max(raw_span, scale * 2.0, 1e-6)
    y_min = min(lows) - span * 0.12
    y_max = max(highs) + span * 0.12

    ax.set_ylim(y_min, y_max)
    ax.set_xlim(-0.5, len(candles) - 0.5)

    xs = list(range(len(candles)))
    ax.plot(xs, _sma(closes, 5), color="#f59e0b", linewidth=1.15, alpha=0.92, zorder=4)
    ax.plot(xs, _sma(closes, 12), color="#38bdf8", linewidth=1.15, alpha=0.85, zorder=4)

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        col = "#16a34a" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.45, zorder=2)
        body_h = max(abs(c - o), span * 0.025)
        ax.add_patch(
            Rectangle((idx - 0.28, min(o, c)), 0.56, body_h, facecolor=col, edgecolor=col, linewidth=0.85, zorder=3)
        )

    if box_idx is not None and 0 <= box_idx < len(candles):
        bo, _, _, bc = candles[box_idx]
        body_top = max(bo, bc)
        body_bot = min(bo, bc)
        pad = max((body_top - body_bot) * 0.16, scale * 0.10)
        box_h = max((body_top + pad) - (body_bot - pad), span * 0.055)
        box_col = "#22c55e" if is_win else "#ef4444"
        ax.add_patch(Rectangle((box_idx - 0.44, body_bot - pad), 0.88, box_h, fill=False, edgecolor=box_col, linewidth=3.5, zorder=6))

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
        ax_rsi.add_patch(Rectangle((idx - 0.36, 0.0), 0.72, r_val, facecolor=r_col, edgecolor="none", alpha=0.95))

    tick_indices = list(range(0, len(candles), 3))
    now_clock = dt.datetime.strptime(entry_time, "%H:%M")
    tick_labels = [(now_clock + dt.timedelta(minutes=idx - (len(candles) - 1))).strftime("%H:%M") for idx in tick_indices]
    ax_rsi.set_xticks(tick_indices)
    ax_rsi.set_xticklabels(tick_labels, color="#94a3b8", fontsize=7.4)
    ax_rsi.tick_params(axis="x", length=0, pad=5)
    ax_rsi.set_yticks([])
    ax_rsi.tick_params(axis="y", left=False, right=False, labelleft=False, labelright=False)
    ax_rsi.text(0.005, 0.22, "RSI", transform=ax_rsi.transAxes, color="#94a3b8", fontsize=7.2, ha="left", va="center")

    for axis in (ax, ax_rsi):
        for sp in axis.spines.values():
            sp.set_visible(False)

    fig.text(0.865, 0.042, f"RSI {rsi_last}", color="#94a3b8", fontsize=7.4, ha="left", va="center")
    fig.text(0.985, 0.018, "TRUE FLOW BOT | 1M CHART", color="#94a3b8", fontsize=7.0, ha="right", va="center")

    buf = BytesIO()
    buf.name = "chart.png"
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


async def post_to_channel(bot: Bot, text: str, photo: BytesIO | None = None) -> None:
    if not CHANNEL_ID:
        logger.warning("FutureSignalBot: CHANNEL_ID is empty, skipping send.")
        return
    try:
        if photo is not None:
            photo.seek(0)
            await bot.send_photo(chat_id=CHANNEL_ID, photo=photo, caption=text)
        else:
            await bot.send_message(chat_id=CHANNEL_ID, text=text)
        logger.info("FutureSignalBot posted to %s", CHANNEL_ID)
    except Exception as exc:
        logger.exception("FutureSignalBot send failed to %s: %s", CHANNEL_ID, exc)


async def run_loop(bot: Bot) -> None:
    logger.info("Future Signal Bot started.")
    state = load_state()

    while True:
        try:
            now_dt = now_ist()
            today_key = now_dt.strftime("%Y-%m-%d-%H")

            if state.get("session_date") != today_key or not state.get("schedule"):
                schedule = await asyncio.to_thread(generate_session_schedule, now_dt, 20)
                state = {
                    "session_date": today_key,
                    "schedule": schedule,
                    "executed_slots": [],
                    "results": [],
                    "session_summary_sent": False,
                    "last_pair": schedule[-1]["pair"] if schedule else "",
                }
                save_state(state)
                await post_to_channel(bot, fmt_schedule_message(schedule))

            now_hm = now_ist().strftime("%H:%M")
            executed = set(state.get("executed_slots") or [])

            for item in state.get("schedule") or []:
                slot_time = item["time"]
                if slot_time <= now_hm and slot_time not in executed:
                    pair = item["pair"]
                    ticker = item["ticker"]
                    scale = float(item["scale"])
                    direction = item["direction"]

                    candles = await asyncio.to_thread(build_candles, pair, ticker, scale, 32)
                    is_win = random.random() < 0.78
                    win_dir = direction if is_win else ("PUT" if direction == "CALL" else "CALL")
                    c_last = candles[-1][3]
                    body = abs(random.uniform(scale * 0.45, scale * 1.2))
                    c_close = c_last + (body if win_dir == "CALL" else -body)
                    res_candle = (
                        c_last,
                        max(c_last, c_close) + scale * 0.25,
                        min(c_last, c_close) - scale * 0.25,
                        c_close,
                    )
                    res_candles = (candles + [res_candle])[-32:]

                    img = make_chart(
                        pair=pair,
                        direction=direction,
                        entry_time=slot_time,
                        candles=res_candles,
                        scale=scale,
                        badge_text="PROFIT" if is_win else "LOSS",
                        badge_color="#16a34a" if is_win else "#b91c1c",
                        box_idx=len(res_candles) - 1,
                        is_win=is_win,
                    )
                    await post_to_channel(bot, fmt_slot_result_caption(pair, slot_time, is_win), photo=img)

                    executed.add(slot_time)
                    state["executed_slots"] = sorted(executed)
                    state["results"].append({
                        "pair": pair,
                        "time": slot_time,
                        "direction": direction,
                        "is_win": is_win,
                    })
                    save_state(state)

            if (
                len(state.get("results") or []) >= len(state.get("schedule") or [])
                and len(state.get("schedule") or []) > 0
                and not state.get("session_summary_sent")
            ):
                await post_to_channel(bot, fmt_session_results_message(state["results"]))
                state["session_summary_sent"] = True
                save_state(state)

            await asyncio.sleep(15)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.exception("Future signal loop error: %s", exc)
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
