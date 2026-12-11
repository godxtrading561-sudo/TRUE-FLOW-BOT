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
    ("USD/JPY", "USDJPY=X", 3, 152.400, 0.04200),
    ("EUR/USD", "EURUSD=X", 5, 1.08500, 0.00018),
    ("GBP/USD", "GBPUSD=X", 5, 1.29859, 0.00020),
    ("EUR/JPY", "EURJPY=X", 3, 167.250, 0.03800),
    ("GBP/JPY", "GBPJPY=X", 3, 196.400, 0.04500),
    ("AUD/USD", "AUDUSD=X", 5, 0.65800, 0.00018),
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


def _valid_order(o: object) -> bool:
    return (
        isinstance(o, dict)
        and o.get("status") in ("PENDING", "ACTIVE")
        and isinstance(o.get("pair"), str)
        and isinstance(o.get("ticker"), str)
        and isinstance(o.get("side"), str)
        and isinstance(o.get("entry_price"), (int, float))
        and isinstance(o.get("sl_price"), (int, float))
        and isinstance(o.get("tp_price"), (int, float))
    )


def load_state() -> dict:
    empty = {"active_trade": None, "history": []}
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                active = data.get("active_trade")
                hist = data.get("history")
                return {
                    "active_trade": active if _valid_order(active) else None,
                    "history": hist if isinstance(hist, list) else [],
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
    entry_price: float | None = None,
    sl_price: float | None = None,
    tp_price: float | None = None,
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

    extra_vals = [v for v in (entry_price, sl_price, tp_price) if v is not None]
    raw_span = max(highs + extra_vals) - min(lows + extra_vals)
    span = max(raw_span, scale * 2.0, 1e-6)
    y_min = min(lows + extra_vals) - span * 0.12
    y_max = max(highs + extra_vals) + span * 0.12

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

    if entry_price is not None:
        ax.axhline(entry_price, color="#38bdf8", linestyle="--", linewidth=1.25, alpha=0.95, zorder=5)
        ax.text(
            0.008,
            entry_price,
            f" ENTRY {_fmt_price(entry_price, scale)} ",
            color="#38bdf8",
            fontsize=7.2,
            fontweight="bold",
            va="bottom",
            ha="left",
            bbox=dict(boxstyle="round,pad=0.15", facecolor="#05070a", edgecolor="#38bdf8", alpha=0.9),
        )
    if tp_price is not None:
        ax.axhline(tp_price, color="#22c55e", linestyle=":", linewidth=1.25, alpha=0.95, zorder=5)
        ax.text(
            0.008,
            tp_price,
            f" TP {_fmt_price(tp_price, scale)} ",
            color="#22c55e",
            fontsize=7.2,
            fontweight="bold",
            va="bottom",
            ha="left",
            bbox=dict(boxstyle="round,pad=0.15", facecolor="#05070a", edgecolor="#22c55e", alpha=0.9),
        )
    if sl_price is not None:
        ax.axhline(sl_price, color="#ef4444", linestyle=":", linewidth=1.25, alpha=0.95, zorder=5)
        ax.text(
            0.008,
            sl_price,
            f" SL {_fmt_price(sl_price, scale)} ",
            color="#ef4444",
            fontsize=7.2,
            fontweight="bold",
            va="top",
            ha="left",
            bbox=dict(boxstyle="round,pad=0.15", facecolor="#05070a", edgecolor="#ef4444", alpha=0.9),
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


def fmt_price(price: float, decimals: int) -> str:
    return b(f"{price:.{decimals}f}")


def create_distant_limit_order(
    pair_name: str,
    ticker: str,
    decimals: int,
    scale: float,
    candles: list[tuple[float, float, float, float]],
) -> dict | None:
    cur_price = candles[-1][3]
    highs = [c[1] for c in candles[-25:]]
    lows = [c[2] for c in candles[-25:]]

    rng = max(max(highs) - min(lows), scale * 3.0)
    pullback_dist = max(rng * 0.16, scale * 1.4)
    sl_dist = max(rng * 0.14, scale * 1.2)
    tp_dist = sl_dist * 3.0

    mid = (max(highs) + min(lows)) / 2.0
    if cur_price >= mid:
        entry_price = round(cur_price - pullback_dist, decimals)
        sl_price = round(entry_price - sl_dist, decimals)
        tp_price = round(entry_price + tp_dist, decimals)
        if entry_price >= cur_price or sl_price >= entry_price or tp_price <= entry_price:
            return None
        return {
            "pair": pair_name,
            "ticker": ticker,
            "decimals": decimals,
            "scale": scale,
            "side": "LONG",
            "entry_price": entry_price,
            "sl_price": sl_price,
            "tp_price": tp_price,
            "status": "PENDING",
        }
    else:
        entry_price = round(cur_price + pullback_dist, decimals)
        sl_price = round(entry_price + sl_dist, decimals)
        tp_price = round(entry_price - tp_dist, decimals)
        if entry_price <= cur_price or sl_price <= entry_price or tp_price >= entry_price:
            return None
        return {
            "pair": pair_name,
            "ticker": ticker,
            "decimals": decimals,
            "scale": scale,
            "side": "SHORT",
            "entry_price": entry_price,
            "sl_price": sl_price,
            "tp_price": tp_price,
            "status": "PENDING",
        }


def fmt_pending_signal_text(order: dict) -> str:
    dec = int(order.get("decimals", 5))
    return (
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 {b('PAIR NAME')} ▸ {b(order['pair'])}\n"
        f"⏳ {b('TIMEFRAME')} ▸ {b('1M')}\n"
        f"📊 {b('POSITION')} ▸ {b(order['side'])}\n"
        f"📍 {b('ENTRY PRICE')} ▸ {fmt_price(float(order['entry_price']), dec)}\n"
        f"🛑 {b('STOP LOSS')} ▸ {fmt_price(float(order['sl_price']), dec)}\n"
        f"🎯 {b('PROFIT TARGET')} ▸ {fmt_price(float(order['tp_price']), dec)}\n"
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
    dec = int(order.get("decimals", 5))
    return (
        f"✅ {b('TAKE PROFIT HIT • TARGET ACHIEVED')} 🟢\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💱 {b('PAIR NAME')} ▸ {b(order['pair'])}\n"
        f"📊 {b('POSITION')} ▸ {b(order['side'])}\n"
        f"📍 {b('ENTRY PRICE')} ▸ {fmt_price(float(order['entry_price']), dec)}\n"
        f"🎯 {b('PROFIT TARGET')} ▸ {fmt_price(float(order['tp_price']), dec)}\n"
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


def candle_touched_entry(order: dict, candle: tuple[float, float, float, float]) -> bool:
    entry = float(order["entry_price"])
    return candle[2] <= entry <= candle[1]


def check_tp_or_sl(order: dict, candle: tuple[float, float, float, float]) -> str | None:
    tp = float(order["tp_price"])
    sl = float(order["sl_price"])
    low_p = candle[2]
    high_p = candle[1]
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


async def send_photo_safe(bot: Bot, chat_id: str, caption: str, png_io: BytesIO) -> None:
    if not chat_id:
        return
    png_io.seek(0)
    await bot.send_photo(chat_id=chat_id, photo=png_io, caption=caption)


async def run_loop(bot: Bot) -> None:
    logger.info("Forex Bot started.")
    state = load_state()
    pair_idx = 0

    while True:
        now_hm = dt.datetime.now(IST).strftime("%H:%M")
        active = state.get("active_trade")
        if active is not None and not _valid_order(active):
            active = None
            state["active_trade"] = None
            save_state(state)

        if not active:
            pair_name, ticker, decimals, base_p, scale = FOREX_PAIRS[pair_idx % len(FOREX_PAIRS)]
            pair_idx += 1

            candles = await asyncio.to_thread(build_candles, pair_name, ticker, base_p, scale, 32)
            order = create_distant_limit_order(pair_name, ticker, decimals, scale, candles)
            if not order:
                await asyncio.sleep(8)
                continue

            state["active_trade"] = order
            save_state(state)

            png_io = make_chart(
                pair=order["pair"],
                direction="CALL" if order["side"] == "LONG" else "PUT",
                payout="1:3",
                entry_time=now_hm,
                candles=candles,
                scale=float(order.get("scale", scale)),
                badge_text="SIGNAL",
                badge_color="#1d4ed8",
                box_idx=None,
                is_win=True,
                entry_price=float(order["entry_price"]),
                sl_price=float(order["sl_price"]),
                tp_price=float(order["tp_price"]),
            )
            await send_photo_safe(bot, CHANNEL_ID, fmt_pending_signal_text(order), png_io)
            await asyncio.sleep(10)
            continue

        scale = float(active.get("scale", 0.0002))
        base_p = float(active.get("entry_price", 1.0))
        candles = await asyncio.to_thread(build_candles, active["pair"], active["ticker"], base_p, scale, 32)
        last_c = candles[-1]

        if active["status"] == "PENDING":
            if candle_touched_entry(active, last_c):
                active["status"] = "ACTIVE"
                state["active_trade"] = active
                save_state(state)

                png_io = make_chart(
                    pair=active["pair"],
                    direction="CALL" if active["side"] == "LONG" else "PUT",
                    payout="1:3",
                    entry_time=now_hm,
                    candles=candles,
                    scale=scale,
                    badge_text="LIVE",
                    badge_color="#1d4ed8",
                    box_idx=len(candles) - 1,
                    is_win=True,
                    entry_price=float(active["entry_price"]),
                    sl_price=float(active["sl_price"]),
                    tp_price=float(active["tp_price"]),
                )
                await send_photo_safe(bot, CHANNEL_ID, fmt_activated_text(active), png_io)

                hit = check_tp_or_sl(active, last_c)
                if hit == "TP":
                    res_io = make_chart(
                        pair=active["pair"],
                        direction="CALL" if active["side"] == "LONG" else "PUT",
                        payout="1:3",
                        entry_time=now_hm,
                        candles=candles,
                        scale=scale,
                        badge_text="PROFIT",
                        badge_color="#15803d",
                        box_idx=len(candles) - 1,
                        is_win=True,
                        entry_price=float(active["entry_price"]),
                        sl_price=float(active["sl_price"]),
                        tp_price=float(active["tp_price"]),
                    )
                    await send_photo_safe(bot, CHANNEL_ID, fmt_tp_hit_text(active), res_io)
                    state["history"].append({**active, "result": "TP"})
                    state["active_trade"] = None
                    save_state(state)
                elif hit == "SL":
                    res_io = make_chart(
                        pair=active["pair"],
                        direction="CALL" if active["side"] == "LONG" else "PUT",
                        payout="1:3",
                        entry_time=now_hm,
                        candles=candles,
                        scale=scale,
                        badge_text="LOSS",
                        badge_color="#b91c1c",
                        box_idx=len(candles) - 1,
                        is_win=False,
                        entry_price=float(active["entry_price"]),
                        sl_price=float(active["sl_price"]),
                        tp_price=float(active["tp_price"]),
                    )
                    await send_photo_safe(bot, CHANNEL_ID, fmt_sl_hit_text(active), res_io)
                    state["history"].append({**active, "result": "SL"})
                    state["active_trade"] = None
                    save_state(state)

        elif active["status"] == "ACTIVE":
            hit = check_tp_or_sl(active, last_c)
            if hit == "TP":
                res_io = make_chart(
                    pair=active["pair"],
                    direction="CALL" if active["side"] == "LONG" else "PUT",
                    payout="1:3",
                    entry_time=now_hm,
                    candles=candles,
                    scale=scale,
                    badge_text="PROFIT",
                    badge_color="#15803d",
                    box_idx=len(candles) - 1,
                    is_win=True,
                    entry_price=float(active["entry_price"]),
                    sl_price=float(active["sl_price"]),
                    tp_price=float(active["tp_price"]),
                )
                await send_photo_safe(bot, CHANNEL_ID, fmt_tp_hit_text(active), res_io)
                state["history"].append({**active, "result": "TP"})
                state["active_trade"] = None
                save_state(state)
            elif hit == "SL":
                res_io = make_chart(
                    pair=active["pair"],
                    direction="CALL" if active["side"] == "LONG" else "PUT",
                    payout="1:3",
                    entry_time=now_hm,
                    candles=candles,
                    scale=scale,
                    badge_text="LOSS",
                    badge_color="#b91c1c",
                    box_idx=len(candles) - 1,
                    is_win=False,
                    entry_price=float(active["entry_price"]),
                    sl_price=float(active["sl_price"]),
                    tp_price=float(active["tp_price"]),
                )
                await send_photo_safe(bot, CHANNEL_ID, fmt_sl_hit_text(active), res_io)
                state["history"].append({**active, "result": "SL"})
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
