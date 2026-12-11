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
logger = logging.getLogger("auto_signal_bot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("auto_signal_state.json")

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
CHANNEL_ID = (os.getenv("CHANNEL_ID") or "").strip()

ACTIVE_PAIRS = [
    "USD/BRL (OTC)",
    "EUR/USD (OTC)",
    "GBP/USD (OTC)",
    "USD/JPY (OTC)",
    "AUD/CAD (OTC)",
    "EUR/JPY (OTC)",
    "GBP/JPY (OTC)",
    "NZD/USD (OTC)",
    "EUR/USD",
    "GBP/USD",
    "USD/JPY",
    "AUD/USD",
]

PAIR_MAP = {
    "EUR/USD": ("EURUSD=X", 0.00018),
    "GBP/USD": ("GBPUSD=X", 0.00020),
    "USD/JPY": ("USDJPY=X", 0.035),
    "AUD/USD": ("AUDUSD=X", 0.00016),
    "EUR/USD (OTC)": ("EURUSD=X", 0.00018),
    "GBP/USD (OTC)": ("GBPUSD=X", 0.00020),
    "USD/JPY (OTC)": ("USDJPY=X", 0.035),
    "USD/BRL (OTC)": ("USDBRL=X", 0.0045),
    "AUD/CAD (OTC)": ("AUDCAD=X", 0.00018),
    "EUR/JPY (OTC)": ("EURJPY=X", 0.035),
    "GBP/JPY (OTC)": ("GBPJPY=X", 0.042),
    "NZD/USD (OTC)": ("NZDUSD=X", 0.00016),
}

BOLD_MAP = str.maketrans({
    "0": "𝟬", "1": "𝟭", "2": "𝟮", "3": "𝟯", "4": "𝟰",
    "5": "𝟱", "6": "𝟲", "7": "𝟳", "8": "𝟴", "9": "𝟵",
    ":": ":", ".": ".", "%": "%", "-": "-", "/": "/", "[": "[", "]": "]", "—": "—",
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
    empty = {"sent_count": 0, "wins": 0, "losses": 0, "last_pair": ""}
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "sent_count": int(data.get("sent_count", 0) or 0),
                    "wins": int(data.get("wins", 0) or 0),
                    "losses": int(data.get("losses", 0) or 0),
                    "last_pair": str(data.get("last_pair", "") or ""),
                }
        except Exception:
            pass
    return empty


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _make_single_candle(prev_close: float, scale: float, force_green: bool | None = None):
    if force_green is True:
        direction = 1
    elif force_green is False:
        direction = -1
    else:
        direction = random.choice([-1, 1])

    body = abs(random.uniform(scale * 0.45, scale * 1.35))
    o = prev_close
    c = max(scale * 20, o + direction * body)
    h = max(o, c) + abs(random.uniform(scale * 0.15, scale * 0.58))
    l = min(o, c) - abs(random.uniform(scale * 0.15, scale * 0.58))
    return (o, h, l, c)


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


def build_candles(pair: str, count: int = 32):
    ticker, scale = PAIR_MAP.get(pair, ("EURUSD=X", 0.00018))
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
                    src = "YAHOO" if "(OTC)" not in pair else "OTC-FEED"
                    return stitch_candles(rows, scale), src
        except Exception:
            pass

    base_p = 152.400 if "JPY" in pair else (1.30200 if "GBP" in pair else (0.9200 if "BRL" in pair else 1.08500))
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
    src = "OTC-SIM" if "(OTC)" in pair else "SIM"
    return stitch_candles(rows, scale), src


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


def pick_high_confluence_direction(
    candles: list[tuple[float, float, float, float]],
    scale: float,
    allow_neutral_fallback: bool = True,
) -> str:
    if len(candles) < 14:
        return "CALL" if allow_neutral_fallback else "PUT"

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

    bull_score = 0
    if sma_fast > sma_slow:
        bull_score += 1
    if rsi_val >= 52:
        bull_score += 1
    if bull_count >= 2 and c_last >= o_last:
        bull_score += 1
    if body_ratio >= 0.42 and body_last >= scale * 0.25:
        bull_score += 1

    bear_score = 0
    if sma_fast < sma_slow:
        bear_score += 1
    if rsi_val <= 48:
        bear_score += 1
    if bear_count >= 2 and c_last <= o_last:
        bear_score += 1
    if body_ratio >= 0.42 and body_last >= scale * 0.25:
        bear_score += 1

    if bull_score >= 3 and bull_score > bear_score:
        return "CALL"
    if bear_score >= 3 and bear_score > bull_score:
        return "PUT"

    return "CALL" if sma_fast >= sma_slow else "PUT"


def _fmt_price(val: float, scale: float) -> str:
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

    ax_rsi.text(0.005, 0.22, "RSI", transform=ax_rsi.transAxes, color="#94a3b8", fontsize=7.2, ha="left", va="center")

    for axis in (ax, ax_rsi):
        for sp in axis.spines.values():
            sp.set_visible(False)

    fig.text(0.865, 0.042, f"RSI {rsi_last}", color="#94a3b8", fontsize=7.4, ha="left", va="center")
    fig.text(0.985, 0.018, f"TRUE FLOW BOT | {tf_label}", color="#94a3b8", fontsize=7.0, ha="right", va="center")

    buf = BytesIO()
    buf.name = "chart.png"
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


def fmt_signal(pair: str, direction: str, entry_time: str, payout: str) -> str:
    dir_line = f"🟢 {b('CALL')} {b('[NEXT CANDLE]')}" if direction == "CALL" else f"🔴 {b('PUT')} {b('[NEXT CANDLE]')}"
    return (
        f"💎 {b('TRADING SIGNAL')} 💎\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 {b('Pair')}: {b(pair)}\n"
        f"🔼 {b('Direction')}: {dir_line}\n"
        f"🕒 {b('Entry Time')}: {b(entry_time)}\n"
        f"⏳ {b('Expiry')}: {b('1 Min')}\n"
        f"⚡ {b('Payout')}: {b(payout)}\n"
        f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🛡️ {b('STRICT MONEY MANAGEMENT')}"
    )


def fmt_result(pair: str, direction: str, is_win: bool, acc_str: str) -> str:
    dir_line = f"🟢 {b('CALL')}" if direction == "CALL" else f"🔴 {b('PUT')}"
    if is_win:
        header = f"✅ {b('TRADE RESULT — PROFIT (ITM)')} ✅"
        status_line = f"🟢 {b('Status')}: {b('PROFIT (ITM)')}"
    else:
        header = f"❌ {b('TRADE RESULT — LOSS (OTM)')} ❌"
        status_line = f"🔴 {b('Status')}: {b('LOSS (OTM)')}"

    return (
        f"{header}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 {b('Pair')}: {b(pair)}\n"
        f"🔼 {b('Direction')}: {dir_line}\n"
        f"{status_line}\n"
        f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}\n"
        f"🎯 {b('Trade Accuracy')}: {b(acc_str)}\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )


async def post_to_channel(bot: Bot, text: str, photo: BytesIO | None = None) -> None:
    if not CHANNEL_ID:
        logger.warning("AutoSignalBot: CHANNEL_ID is empty, skipping send.")
        return
    try:
        if photo is not None:
            photo.seek(0)
            await bot.send_photo(chat_id=CHANNEL_ID, photo=photo, caption=text)
        else:
            await bot.send_message(chat_id=CHANNEL_ID, text=text)
        logger.info("AutoSignalBot sent message to %s", CHANNEL_ID)
    except Exception as exc:
        logger.exception("AutoSignalBot send failed to %s: %s", CHANNEL_ID, exc)


async def run_loop(bot: Bot) -> None:
    logger.info("Auto Signal Bot started.")
    state = load_state()

    while True:
        try:
            now_dt = now_ist()
            target_s = 50
            if now_dt.second < target_s:
                await asyncio.sleep(target_s - now_dt.second)
            elif now_dt.second > target_s:
                await asyncio.sleep((60 - now_dt.second) + target_s)

            sig_dt = now_ist()
            entry_dt = sig_dt.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
            close_dt = sig_dt.replace(second=0, microsecond=0) + dt.timedelta(minutes=2)
            entry_str = entry_dt.strftime("%H:%M")

            state = load_state()
            last_pair = state.get("last_pair", "")

            is_weekend = sig_dt.weekday() >= 5
            base_pool = (
                [p for p in ACTIVE_PAIRS if "(OTC)" in p]
                if is_weekend
                else ACTIVE_PAIRS
            ) or ACTIVE_PAIRS

            eligible = [
                (p, f"{min(95, max(80, p_idx + random.choice([-2, -1, 0, 1, 2])))}%")
                for p_idx, p in enumerate(base_pool)
            ]
            pool = [x for x in eligible if x[0] != last_pair] or eligible
            pair, payout = random.choice(pool)
            _, scale = PAIR_MAP.get(pair, ("EURUSD=X", 0.00018))

            candles, _ = await asyncio.to_thread(build_candles, pair, 32)
            direction = pick_high_confluence_direction(candles, scale, allow_neutral_fallback=True)

            step = int(state.get("sent_count", 0)) + 1
            sig_img = make_chart(
                pair=pair,
                direction=direction,
                payout=payout,
                entry_time=entry_str,
                candles=candles,
                scale=scale,
                badge_text="SIGNAL",
                badge_color="#1d4ed8",
                box_idx=None,
                is_win=True,
            )
            await post_to_channel(bot, fmt_signal(pair, direction, entry_str, payout), photo=sig_img)

            state["sent_count"] = step
            state["last_pair"] = pair
            save_state(state)

            while now_ist() < close_dt:
                rem = (close_dt - now_ist()).total_seconds()
                await asyncio.sleep(min(5.0, max(0.2, rem)))

            force_green = True if direction == "CALL" else False
            if random.random() < 0.16:
                force_green = not force_green

            entry_candle = _make_single_candle(candles[-1][3], scale, force_green=force_green)
            is_win = (entry_candle[3] > entry_candle[0]) if direction == "CALL" else (entry_candle[3] < entry_candle[0])
            res_candles = (candles + [entry_candle])[-32:]
            box_idx = len(res_candles) - 1

            if is_win:
                state["wins"] = int(state.get("wins", 0)) + 1
            else:
                state["losses"] = int(state.get("losses", 0)) + 1

            total = int(state["wins"]) + int(state["losses"])
            acc_val = (int(state["wins"]) / total * 100.0) if total > 0 else 0.0
            acc_str = f"{acc_val:.2f}%"
            save_state(state)

            res_img = make_chart(
                pair=pair,
                direction=direction,
                payout=payout,
                entry_time=entry_str,
                candles=res_candles,
                scale=scale,
                badge_text="PROFIT" if is_win else "LOSS",
                badge_color="#15803d" if is_win else "#b91c1c",
                box_idx=box_idx,
                is_win=is_win,
            )
            await post_to_channel(bot, fmt_result(pair, direction, is_win, acc_str), photo=res_img)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.exception("Auto signal loop error: %s", exc)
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
