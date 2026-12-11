import asyncio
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
    ("CADJPY", "CADJPY=X", "PUT", 88, 108.500, 0.03500),
    ("AUDCAD", "AUDCAD=X", "PUT", 85, 0.94340, 0.00018),
    ("USDCHF", "USDCHF=X", "CALL", 86, 0.88200, 0.00022),
    ("USDCAD", "USDCAD=X", "CALL", 84, 1.38500, 0.00025),
    ("AUDUSD", "AUDUSD=X", "CALL", 85, 0.65800, 0.00018),
    ("EURGBP", "EURGBP=X", "CALL", 83, 0.83400, 0.00018),
    ("USDJPY", "USDJPY=X", "CALL", 86, 152.400, 0.04200),
    ("GBPCAD", "GBPCAD=X", "CALL", 87, 1.79800, 0.00026),
    ("AUDCHF", "AUDCHF=X", "PUT", 84, 0.58100, 0.00018),
    ("EURCAD", "EURCAD=X", "CALL", 85, 1.50200, 0.00025),
    ("GBPUSD", "GBPUSD=X", "CALL", 86, 1.29859, 0.00020),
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


def _valid_slot(s: object) -> bool:
    return (
        isinstance(s, dict)
        and isinstance(s.get("time_str"), str)
        and bool(s.get("time_str"))
        and isinstance(s.get("pair"), str)
        and isinstance(s.get("ticker"), str)
        and isinstance(s.get("direction"), str)
    )


def load_state() -> dict:
    empty = {"batch_id": "", "slots": [], "results": []}
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                slots = data.get("slots")
                results = data.get("results")
                if isinstance(slots, list) and all(_valid_slot(x) for x in slots):
                    return {
                        "batch_id": str(data.get("batch_id", "")),
                        "slots": slots,
                        "results": results if isinstance(results, list) else [],
                    }
        except Exception:
            pass
    return empty


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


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


def build_candles(pair: str, ticker: str, base_p: float, scale: float, count: int = 32):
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

    price = base_p
    rows = []
    wave_dir = random.choice([-1, 1])
    wave_len = random.randint(4, 7)
    wave_step = 0
    for i in range(count):
        if wave_step >= wave_len:
            wave_dir = -wave_dir if random.random() < 0.75 else wave_dir
            wave_len = random.randint(4, 7)
            wave_step = 0
        is_pullback = (i % 3 == 2) and (random.random() < 0.65)
        step_dir = (-wave_dir) if is_pullback else wave_dir
        body_mag = abs(random.uniform(scale * 0.22, scale * 0.68)) if is_pullback else abs(random.uniform(scale * 0.50, scale * 1.45))
        o = price
        c = max(scale * 20, o + step_dir * body_mag)
        h = max(o, c) + abs(random.uniform(scale * 0.15, scale * 0.62))
        l = min(o, c) - abs(random.uniform(scale * 0.15, scale * 0.62))
        rows.append((o, h, l, c))
        price = c
        wave_step += 1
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


def _fmt_price(val: float, scale: float) -> str:
    if scale >= 1.0:
        return f"{val:.2f}"
    if scale >= 0.01:
        return f"{val:.3f}"
    return f"{val:.5f}"


def make_chart(
    pair: str,
    direction: str,
    payout: str,
    entry_time: str,
    candles,
    scale: float,
    badge_text: str = "SIGNAL",
    badge_color: str = "#1d4ed8",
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

    clean_pair = pair.replace(" (OTC)", "-OTC").replace("/", "")
    side_txt = "BUY" if direction == "CALL" else "SELL"
    tf_label = "1M OTC CHART" if "(OTC)" in pair else "1M CHART"

    fig.text(0.015, 0.952, clean_pair, color="#e2e8f0", fontsize=9.2, fontweight="bold", ha="left", va="center")
    fig.text(
        0.015,
        0.912,
        f"{clean_pair} | M1 | {side_txt} | {payout} Payout | {entry_time} UTC+5:30",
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
    sma_fast = _sma(closes, 5)
    sma_slow = _sma(closes, 12)
    ax.plot(xs, sma_fast, color="#f59e0b", linewidth=1.15, alpha=0.92, zorder=4)
    ax.plot(xs, sma_slow, color="#38bdf8", linewidth=1.15, alpha=0.85, zorder=4)

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        col = "#16a34a" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.45, zorder=2)
        body_h = max(abs(c - o), span * 0.025)
        ax.add_patch(
            Rectangle(
                (idx - 0.28, min(o, c)),
                0.56,
                body_h,
                facecolor=col,
                edgecolor=col,
                linewidth=0.85,
                zorder=3,
            )
        )

    if box_idx is not None and 0 <= box_idx < len(candles):
        bo, bh, bl, bc = candles[box_idx]
        body_top = max(bo, bc)
        body_bot = min(bo, bc)
        pad = max((body_top - body_bot) * 0.16, scale * 0.10)
        box_top = body_top + pad
        box_bot = body_bot - pad
        box_h = max(box_top - box_bot, span * 0.055)
        box_col = "#22c55e" if is_win else "#ef4444"

        ax.add_patch(
            Rectangle(
                (box_idx - 0.44, box_bot),
                0.88,
                box_h,
                fill=False,
                edgecolor=box_col,
                linewidth=3.5,
                zorder=6,
            )
        )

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
    now_clock = dt.datetime.strptime(entry_time, "%H:%M")
    tick_labels = []
    for idx in tick_indices:
        offset_min = idx - (len(candles) - 1)
        dt_lbl = now_clock + dt.timedelta(minutes=offset_min)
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
        f"TRUE FLOW BOT | {tf_label}",
        color="#94a3b8",
        fontsize=7.0,
        ha="right",
        va="center",
    )

    buf = BytesIO()
    buf.name = "chart.png"
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


def build_schedule(start_ist: dt.datetime, count: int = 20) -> list[dict]:
    slots = []
    cur = start_ist.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    for idx in range(count):
        pair, ticker, direction, payout, base_p, scale = SCHEDULE_POOL[idx % len(SCHEDULE_POOL)]
        slots.append({
            "num": f"{idx + 1:02d}",
            "pair": pair,
            "ticker": ticker,
            "time_str": cur.strftime("%H:%M"),
            "direction": direction,
            "payout": payout,
            "base_p": base_p,
            "scale": scale,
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
    wins = sum(1 for r in results if r.get("won"))
    losses = len(results) - wins
    acc = (wins / len(results) * 100.0) if results else 0.0
    loss_slots = [r.get("time_str", "") for r in results if not r.get("won")]

    lines = [
        f"🤖 {b('TRUE FLOW BOT • SESSION RESULTS')} 📊",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for r in results:
        res_lbl = "𝗪𝗜𝗡 ✅" if r.get("won") else "𝗟𝗢𝗦𝗦 ❌"
        lines.append(f"{b(str(r.get('num', '00')))} 💠 {b('M1 ' + str(r.get('pair', '')))} • {b(str(r.get('time_str', '')))} • {res_lbl}")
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


async def send_msg_safe(bot: Bot, chat_id: str, text: str) -> None:
    if not chat_id:
        return
    await bot.send_message(chat_id=chat_id, text=text)


async def send_photo_safe(bot: Bot, chat_id: str, caption: str, png_io: BytesIO) -> None:
    if not chat_id:
        return
    png_io.seek(0)
    await bot.send_photo(chat_id=chat_id, photo=png_io, caption=caption)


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
            if not _valid_slot(s):
                continue
            if not s.get("evaluated") and s["time_str"] <= now_hm:
                base_p = float(s.get("base_p", 1.0))
                scale = float(s.get("scale", 0.0002))
                candles = await asyncio.to_thread(build_candles, s["pair"], s["ticker"], base_p, scale, 32)
                last_c = candles[-1]
                won = (last_c[3] > last_c[0]) if s["direction"] == "CALL" else (last_c[3] < last_c[0])
                s["evaluated"] = True
                updated = True

                results.append({
                    "num": s.get("num", "00"),
                    "pair": s["pair"],
                    "time_str": s["time_str"],
                    "won": won,
                })

                tag = "PROFIT 🟢" if won else "LOSS 🔴"
                caption = f"🔥 {b('M1 ' + s['pair'])} | {b(s['time_str'])} | {b(tag)}"
                png_io = make_chart(
                    pair=s["pair"],
                    direction=s["direction"],
                    payout=f"{int(s.get('payout', 85))}%",
                    entry_time=s["time_str"],
                    candles=candles,
                    scale=scale,
                    badge_text="PROFIT" if won else "LOSS",
                    badge_color="#15803d" if won else "#b91c1c",
                    box_idx=len(candles) - 1,
                    is_win=won,
                )
                await send_photo_safe(bot, CHANNEL_ID, caption, png_io)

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
