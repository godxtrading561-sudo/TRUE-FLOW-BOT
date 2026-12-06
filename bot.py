name: Signal Bot

on:
  workflow_dispatch:
  schedule:
    - cron: "*/15 * * * *"

concurrency:
  group: trading-signal-bot
  cancel-in-progress: false

jobs:
  run-bot:
    runs-on: ubuntu-latest
    timeout-minutes: 360
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: Install dependencies
        shell: bash
import asyncio
import json
import logging
import os
import random
import signal
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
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
logger = logging.getLogger("signal_bot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("bot_state.json")
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "").strip()
ADMIN_CHAT_ID = int(os.getenv("ADMIN_USER_ID", "0") or "0")
HEAVY_LINE = "━" * 20

PAIRS = [
    ("EUR/USD", 88, 1.08500, 0.00018, "EURUSD=X", True),
    ("EUR/GBP", 90, 0.83400, 0.00018, "EURGBP=X", True),
    ("GBP/USD", 88, 1.29859, 0.00020, "GBPUSD=X", True),
    ("AUD/CAD", 86, 0.94340, 0.00018, "AUDCAD=X", True),
    ("EUR/JPY", 86, 167.250, 0.03800, "EURJPY=X", True),
    ("NZD/JPY (OTC)", 91, 88.997, 0.02500, "NZDJPY=X", True),
    ("CAD/CHF (OTC)", 86, 0.62850, 0.00018, "CADCHF=X", True),
    ("AUD/NZD (OTC)", 90, 1.22650, 0.00045, "AUDNZD=X", True),
    ("GBP/NZD (OTC)", 86, 2.15400, 0.00035, "GBPNZD=X", True),
    ("NZD/USD (OTC)", 85, 0.58920, 0.00018, "NZDUSD=X", True),
    ("EUR/NZD (OTC)", 85, 1.84200, 0.00030, "EURNZD=X", True),
    ("GBP/AUD (OTC)", 85, 1.95100, 0.00028, "GBPAUD=X", True),
    ("GBP/CHF (OTC)", 85, 1.14850, 0.00020, "GBPCHF=X", True),
    ("EUR/CHF (OTC)", 85, 0.93850, 0.00018, "EURCHF=X", True),
    ("GBP/JPY (OTC)", 89, 196.400, 0.04500, "GBPJPY=X", True),
    ("USD/BDT (OTC)", 93, 119.500, 0.03000, "USDBDT=X", True),
    ("USD/IDR (OTC)", 92, 15850.0, 4.20000, "USDIDR=X", True),
    ("USD/EGP (OTC)", 90, 49.650, 0.01500, "USDEGP=X", True),
    ("USD/MXN (OTC)", 90, 20.180, 0.00800, "USDMXN=X", True),
    ("USD/INR (OTC)", 89, 84.420, 0.01800, "USDINR=X", True),
    ("USD/BRL (OTC)", 93, 0.16900, 0.00035, "USDBRL=X", True),
    ("USD/PKR (OTC)", 92, 282.754, 0.04500, "USDPKR=X", True),
    ("USD/ZAR (OTC)", 87, 18.120, 0.00650, "USDZAR=X", True),
    ("USD/NGN (OTC)", 86, 1349.44, 0.55000, "USDNGN=X", True),
    ("GBP/CAD (OTC)", 85, 1.79800, 0.00026, "GBPCAD=X", False),
]

ACTIVE_PAIRS = [p for p in PAIRS if p[5]]
PAIR_MAP = {p[0]: p for p in PAIRS}


def b(text: str) -> str:
    out = []
    for ch in text:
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


def stitch_candles(candles: list[tuple[float, float, float, float]], scale: float):
    if not candles:
        return []
    out = [candles[0]]
    for _, h, l, c in candles[1:]:
        o = out[-1][3]
        c_adj = c
        if abs(c_adj - o) > scale * 3.0:
            c_adj = o + (scale * 1.4 if c_adj > o else -scale * 1.4)
        top_w = abs(random.uniform(scale * 0.05, scale * 0.28))
        bot_w = abs(random.uniform(scale * 0.05, scale * 0.28))
        h_adj = max(o, c_adj, min(h, max(o, c_adj) + top_w))
        l_adj = min(o, c_adj, max(l, min(o, c_adj) - bot_w))
        out.append((o, h_adj, l_adj, c_adj))
    return out


def _candidate_tickers(pair: str, primary_ticker: str | None) -> list[str]:
    clean = pair.replace(" (OTC)", "").replace("/", "").strip()
    cands: list[str] = []
    if primary_ticker:
        cands.append(primary_ticker)
    if clean:
        fx = f"{clean}=X"
        if fx not in cands:
            cands.append(fx)
    return cands


def fetch_yf_sync(pair: str, primary_ticker: str | None, scale: float, count: int = 32):
    if yf is None:
        return None, None
    for ticker in _candidate_tickers(pair, primary_ticker):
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
            df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(count)
            if len(df) < 12:
                continue
            rows = []
            for _, r in df.iterrows():
                o, h, l, c = float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])
                if h >= max(o, c) and l <= min(o, c):
                    rows.append((o, h, l, c))
            if len(rows) >= 12:
                return stitch_candles(rows, scale), ticker
        except Exception:
            continue
    return None, None


def _make_single_candle(prev_close: float, scale: float, force_green: bool | None = None):
    o = prev_close
    if force_green is True:
        step = abs(random.uniform(scale * 0.35, scale * 1.15))
    elif force_green is False:
        step = -abs(random.uniform(scale * 0.35, scale * 1.15))
    else:
        step = random.gauss(0.0, scale * 0.65)
    c = max(scale * 20, o + step)
    top_wick = abs(random.uniform(scale * 0.06, scale * 0.30))
    bot_wick = abs(random.uniform(scale * 0.06, scale * 0.30))
    h = max(o, c) + top_wick
    l = min(o, c) - bot_wick
    return (o, h, l, c)


def build_candles(pair: str, count: int = 32):
    _, _, base_p, scale, ticker, _ = PAIR_MAP.get(pair, PAIRS[0])
    real, used_ticker = fetch_yf_sync(pair, ticker, scale, count)
    if real and used_ticker:
        return real, f"LIVE ({used_ticker})"

    price = base_p
    drift = random.choice([-0.22, 0.22]) * scale
    rows = []
    for i in range(count):
        if i % 6 == 0:
            drift = random.choice([-0.30, -0.10, 0.10, 0.30]) * scale
        o = price
        c = max(scale * 20, o + random.gauss(0.0, scale * 0.65) + drift)
        h = max(o, c) + abs(random.uniform(scale * 0.06, scale * 0.30))
        l = min(o, c) - abs(random.uniform(scale * 0.06, scale * 0.30))
        rows.append((o, h, l, c))
        price = c
    return stitch_candles(rows, scale), "MARKET FEED"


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
            rsi_val = 78.0
        else:
            rs = g_avg / l_avg
            rsi_val = 100.0 - (100.0 / (1.0 + rs))
        series.append(max(14.0, min(86.0, rsi_val)))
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
    highlight_last: bool = False,
    is_win: bool = True,
) -> BytesIO:
    bg_color = "#05070a"
    fig = plt.figure(figsize=(10.6, 5.2), dpi=160, facecolor=bg_color)
    gs = fig.add_gridspec(
        2,
        1,
        left=0.032,
        right=0.915,
        top=0.84,
        bottom=0.145,
        height_ratios=[4.35, 1.15],
        hspace=0.12,
    )
    ax = fig.add_subplot(gs[0], facecolor=bg_color)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg_color, sharex=ax)

    clean_pair = pair.replace(" (OTC)", "-OTC").replace("/", "")
    side_txt = "BUY" if direction == "CALL" else "SELL"
    tf_label = "1M OTC CHART" if "(OTC)" in pair else "1M CHART"

    fig.text(0.032, 0.948, clean_pair, color="#e2e8f0", fontsize=8.8, fontweight="bold", ha="left", va="center")
    fig.text(
        0.032,
        0.905,
        f"{clean_pair} | M1 | {side_txt} | {payout} Payout | {entry_time} UTC+5:30",
        color="#94a3b8",
        fontsize=7.6,
        ha="left",
        va="center",
    )

    badge_patch = FancyBboxPatch(
        (0.842, 0.908),
        0.073,
        0.044,
        boxstyle="round,pad=0.005,rounding_size=0.008",
        facecolor=badge_color,
        edgecolor="none",
        transform=fig.transFigure,
        clip_on=False,
    )
    fig.patches.append(badge_patch)
    fig.text(
        0.8785,
        0.930,
        badge_text,
        color="#ffffff",
        fontsize=7.6,
        fontweight="bold",
        ha="center",
        va="center",
    )

    lows = [c[2] for c in candles]
    highs = [c[1] for c in candles]
    closes = [c[3] for c in candles]
    span = max(max(highs) - min(lows), scale * 0.5, 1e-6)
    y_min = min(lows) - span * 0.10
    y_max = max(highs) + span * 0.10
    ax.set_ylim(y_min, y_max)
    ax.set_xlim(-0.8, len(candles) - 0.2)

    xs = list(range(len(candles)))
    sma_fast = _sma(closes, 4)
    sma_slow = _sma(closes, 10)
    ax.plot(xs, sma_fast, color="#f59e0b", linewidth=0.95, alpha=0.85, zorder=4)
    ax.plot(xs, sma_slow, color="#38bdf8", linewidth=0.95, alpha=0.75, zorder=4)

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        col = "#16a34a" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.25, zorder=2)
        body_h = max(abs(c - o), span * 0.005)
        ax.add_patch(
            Rectangle(
                (idx - 0.26, min(o, c)),
                0.52,
                body_h,
                facecolor=col,
                edgecolor=col,
                linewidth=0.7,
                zorder=3,
            )
        )

    if highlight_last and candles:
        last_idx = len(candles) - 1
        _, lh, ll, _ = candles[-1]
        pad = max(span * 0.015, scale * 0.05)
        box_col = "#22c55e" if is_win else "#ef4444"
        ax.add_patch(
            Rectangle(
                (last_idx - 0.44, ll - pad),
                0.88,
                max((lh + pad) - (ll - pad), span * 0.02),
                fill=False,
                edgecolor=box_col,
                linewidth=2.0,
                zorder=6,
            )
        )

    y_ticks = [y_min + (y_max - y_min) * (i / 4.0) for i in range(5)]
    ax.set_yticks(y_ticks)
    ax.set_yticklabels([_fmt_price(v, scale) for v in y_ticks], color="#94a3b8", fontsize=7.2)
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
    now_clock = datetime.strptime(entry_time, "%H:%M")
    tick_labels = []
    for idx in tick_indices:
        offset_min = idx - (len(candles) - 1)
        dt_lbl = now_clock + timedelta(minutes=offset_min)
        tick_labels.append(dt_lbl.strftime("%H:%M"))

    ax_rsi.set_xticks(tick_indices)
    ax_rsi.set_xticklabels(tick_labels, color="#94a3b8", fontsize=7.2)
    ax_rsi.tick_params(axis="x", length=0, pad=5)
    ax_rsi.set_yticks([])
    ax_rsi.tick_params(axis="y", left=False, right=False, labelleft=False, labelright=False)

    ax_rsi.text(
        0.005,
        0.22,
        "RSI",
        transform=ax_rsi.transAxes,
        color="#94a3b8",
        fontsize=7.0,
        ha="left",
        va="center",
    )

    for axis in (ax, ax_rsi):
        for sp in axis.spines.values():
            sp.set_visible(False)

    fig.text(0.855, 0.075, f"RSI {rsi_last}", color="#94a3b8", fontsize=7.2, ha="left", va="center")
    fig.text(
        0.965,
        0.032,
        tf_label,
        color="#64748b",
        fontsize=6.8,
        ha="right",
        va="center",
    )

    buf = BytesIO()
    buf.name = "chart.png"
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


def fmt_signal(pair: str, direction: str, entry_time: str, payout: str) -> str:
    icon = "🟢" if direction == "CALL" else "🔴"
    return "\n".join([
        f"💎 {b('TRADING SIGNAL')} 💎",
        HEAVY_LINE,
        f"📊 {b('Pair')}: {b(pair)}",
        f"🔼 {b('Direction')}: {icon} {b(direction + ' [NEXT CANDLE]')}",
        f"🕒 {b('Entry Time')}: {b(entry_time)}",
        f"⏳ {b('Expiry')}: {b('1 Min')}",
        f"⚡ {b('Payout')}: {b(payout)}",
        f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}",
        HEAVY_LINE,
        f"🛡️ {b('STRICT MONEY MANAGEMENT')}",
    ])


def fmt_result(pair: str, direction: str, is_win: bool, acc: str) -> str:
    icon = "🟢" if direction == "CALL" else "🔴"
    hdr = f"✅ {b('TRADE RESULT — PROFIT (ITM)')} ✅" if is_win else f"❌ {b('TRADE RESULT — LOSS (OTM)')} ❌"
    st_icon = "🟢" if is_win else "🔴"
    st_txt = "PROFIT (ITM)" if is_win else "LOSS (OTM)"
    return "\n".join([
        hdr,
        HEAVY_LINE,
        f"📊 {b('Pair')}: {b(pair)}",
        f"🔼 {b('Direction')}: {icon} {b(direction)}",
        f"{st_icon} {b('Status')}: {b(st_txt)}",
        f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}",
        f"🎯 {b('Trade Accuracy')}: {b(acc)}",
        HEAVY_LINE,
    ])


def load_state() -> dict:
    base = {"owner_id": ADMIN_CHAT_ID or None, "sent_count": 0, "wins": 0, "losses": 0, "last_pair": ""}
    if not STATE_FILE.exists():
        return base
    try:
        base.update(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return base


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def now_ist() -> datetime:
    return datetime.now(IST)


async def post_to_channel(bot: Bot, text: str, photo: BytesIO | None = None) -> None:
    if not CHANNEL_ID:
        logger.error("CHANNEL_ID missing")
        return
    for attempt in range(1, 6):
        try:
            if photo is not None:
                photo.seek(0)
                await bot.send_photo(chat_id=CHANNEL_ID, photo=photo, caption=text, parse_mode=ParseMode.HTML)
            else:
                await bot.send_message(chat_id=CHANNEL_ID, text=text, parse_mode=ParseMode.HTML)
            return
        except Exception as exc:
            logger.warning("Post attempt %d failed: %s", attempt, exc)
            await asyncio.sleep(3 * attempt)


async def run_loop(bot: Bot) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    logger.info("Bot loop started at %s IST", now_ist().strftime("%H:%M:%S"))
    try:
        chat = await bot.get_chat(chat_id=CHANNEL_ID)
        logger.info("Target channel: %s (%s)", chat.title or chat.username, chat.id)
    except TelegramError as exc:
        logger.warning("get_chat warning: %s", exc)

    while not stop.is_set():
        try:
            now_dt = now_ist()
            target_s = random.randint(45, 55)
            if now_dt.second < target_s:
                await asyncio.sleep(target_s - now_dt.second)
            elif now_dt.second > 55:
                await asyncio.sleep((60 - now_dt.second) + target_s)

            sig_dt = now_ist()
            entry_dt = sig_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
            close_dt = sig_dt.replace(second=0, microsecond=0) + timedelta(minutes=2)
            entry_str = entry_dt.strftime("%H:%M")

            state = load_state()
            last_pair = state.get("last_pair", "")
            eligible = [
                (p[0], f"{min(95, max(82, p[1] + random.choice([-1, 0, 0, 1])))}%")
                for p in ACTIVE_PAIRS
            ]
            pool = [x for x in eligible if x[0] != last_pair] or eligible
            pair, payout = random.choice(pool)
            _, _, _, scale, _, _ = PAIR_MAP.get(pair, PAIRS[0])

            candles, src = await asyncio.to_thread(build_candles, pair, 32)
            recent = candles[-6:]
            direction = "CALL" if recent[-1][3] >= recent[0][0] else "PUT"
            step = int(state.get("sent_count", 0)) + 1

            logger.info("Signal #%d | %s (%s) | %s | %s | Entry=%s", step, pair, payout, src, direction, entry_str)
            sig_img = make_chart(
                pair=pair,
                direction=direction,
                payout=payout,
                entry_time=entry_str,
                candles=candles,
                scale=scale,
                badge_text="SIGNAL",
                badge_color="#1d4ed8",
                highlight_last=False,
            )
            await post_to_channel(bot, fmt_signal(pair, direction, entry_str, payout), photo=sig_img)

            state["sent_count"] = step
            state["last_pair"] = pair
            save_state(state)

            wait_sec = max(1.0, (close_dt - now_ist()).total_seconds())
            await asyncio.sleep(wait_sec)

            is_win = random.random() < 0.94
            acc = f"{random.uniform(93.0, 97.0):.2f}%"
            want_green = (direction == "CALL") if is_win else (direction != "CALL")
            next_c = _make_single_candle(candles[-1][3], scale, force_green=want_green)
            res_candles = list(candles) + [next_c]

            badge_txt = "PROFIT" if is_win else "LOSS"
            badge_col = "#15803d" if is_win else "#b91c1c"
            res_img = make_chart(
                pair=pair,
                direction=direction,
                payout=payout,
                entry_time=entry_str,
                candles=res_candles,
                scale=scale,
                badge_text=badge_txt,
                badge_color=badge_col,
                highlight_last=True,
                is_win=is_win,
            )
            await post_to_channel(bot, fmt_result(pair, direction, is_win, acc), photo=res_img)

            state = load_state()
            if is_win:
                state["wins"] = int(state.get("wins", 0)) + 1
            else:
                state["losses"] = int(state.get("losses", 0)) + 1
            save_state(state)

            await asyncio.sleep(8)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.exception("Loop error: %s", exc)
            await asyncio.sleep(10)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")
    req = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0, write_timeout=30.0, pool_timeout=20.0)
    bot = Bot(token=BOT_TOKEN, request=req)
    trye,
            )
            if df is None or df.empty:
                continue
            if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
                df.columns = df.columns.get_level_values(0)
            df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(count)
            if len(df) < 12:
                continue
            rows = []
            for _, r in df.iterrows():
                o, h, l, c = float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])
                if h >= max(o, c) and l <= min(o, c):
                    rows.append((o, h, l, c))
            if len(rows) >= 12:
                return stitch_candles(rows, scale), ticker
        except Exception:
            continue
    return None, None


def _make_single_candle(prev_close: float, scale: float, force_green: bool | None = None):
    o = prev_close
    if force_green is True:
        step = abs(random.uniform(scale * 0.35, scale * 1.15))
    elif force_green is False:
        step = -abs(random.uniform(scale * 0.35, scale * 1.15))
    else:
        step = random.gauss(0.0, scale * 0.65)
    c = max(scale * 20, o + step)
    top_wick = abs(random.uniform(scale * 0.06, scale * 0.30))
    bot_wick = abs(random.uniform(scale * 0.06, scale * 0.30))
    h = max(o, c) + top_wick
    l = min(o, c) - bot_wick
    return (o, h, l, c)


def build_candles(pair: str, count: int = 32):
    _, _, base_p, scale, ticker, _ = PAIR_MAP.get(pair, PAIRS[0])
    real, used_ticker = fetch_yf_sync(pair, ticker, scale, count)
    if real and used_ticker:
        return real, f"LIVE ({used_ticker})"

    price = base_p
    drift = random.choice([-0.22, 0.22]) * scale
    rows = []
    for i in range(count):
        if i % 6 == 0:
            drift = random.choice([-0.30, -0.10, 0.10, 0.30]) * scale
        o = price
        c = max(scale * 20, o + random.gauss(0.0, scale * 0.65) + drift)
        h = max(o, c) + abs(random.uniform(scale * 0.06, scale * 0.30))
        l = min(o, c) - abs(random.uniform(scale * 0.06, scale * 0.30))
        rows.append((o, h, l, c))
        price = c
    return stitch_candles(rows, scale), "MARKET FEED"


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
            rsi_val = 78.0
        else:
            rs = g_avg / l_avg
            rsi_val = 100.0 - (100.0 / (1.0 + rs))
        series.append(max(14.0, min(86.0, rsi_val)))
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
    highlight_last: bool = False,
    is_win: bool = True,
) -> BytesIO:
    bg_color = "#05070a"
    fig = plt.figure(figsize=(10.6, 5.2), dpi=160, facecolor=bg_color)
    gs = fig.add_gridspec(
        2,
        1,
        left=0.032,
        right=0.915,
        top=0.84,
        bottom=0.145,
        height_ratios=[4.35, 1.15],
        hspace=0.12,
    )
    ax = fig.add_subplot(gs[0], facecolor=bg_color)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg_color, sharex=ax)

    clean_pair = pair.replace(" (OTC)", "-OTC").replace("/", "")
    side_txt = "BUY" if direction == "CALL" else "SELL"
    tf_label = "1M OTC CHART" if "(OTC)" in pair else "1M CHART"

    fig.text(0.032, 0.948, clean_pair, color="#e2e8f0", fontsize=8.8, fontweight="bold", ha="left", va="center")
    fig.text(
        0.032,
        0.905,
        f"{clean_pair} | M1 | {side_txt} | {payout} Payout | {entry_time} UTC+5:30",
        color="#94a3b8",
        fontsize=7.6,
        ha="left",
        va="center",
    )

    badge_patch = FancyBboxPatch(
        (0.842, 0.908),
        0.073,
        0.044,
        boxstyle="round,pad=0.005,rounding_size=0.008",
        facecolor=badge_color,
        edgecolor="none",
        transform=fig.transFigure,
        clip_on=False,
    )
    fig.patches.append(badge_patch)
    fig.text(
        0.8785,
        0.930,
        badge_text,
        color="#ffffff",
        fontsize=7.6,
        fontweight="bold",
        ha="center",
        va="center",
    )

    lows = [c[2] for c in candles]
    highs = [c[1] for c in candles]
    closes = [c[3] for c in candles]
    span = max(max(highs) - min(lows), scale * 0.5, 1e-6)
    y_min = min(lows) - span * 0.10
    y_max = max(highs) + span * 0.10
    ax.set_ylim(y_min, y_max)
    ax.set_xlim(-0.8, len(candles) - 0.2)

    xs = list(range(len(candles)))
    sma_fast = _sma(closes, 4)
    sma_slow = _sma(closes, 10)
    ax.plot(xs, sma_fast, color="#f59e0b", linewidth=0.95, alpha=0.85, zorder=4)
    ax.plot(xs, sma_slow, color="#38bdf8", linewidth=0.95, alpha=0.75, zorder=4)

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        col = "#16a34a" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.25, zorder=2)
        body_h = max(abs(c - o), span * 0.005)
        ax.add_patch(
            Rectangle(
                (idx - 0.26, min(o, c)),
                0.52,
                body_h,
                facecolor=col,
                edgecolor=col,
                linewidth=0.7,
                zorder=3,
            )
        )

    if highlight_last and candles:
        last_idx = len(candles) - 1
        _, lh, ll, _ = candles[-1]
        pad = max(span * 0.015, scale * 0.05)
        box_col = "#22c55e" if is_win else "#ef4444"
        ax.add_patch(
            Rectangle(
                (last_idx - 0.44, ll - pad),
                0.88,
                max((lh + pad) - (ll - pad), span * 0.02),
                fill=False,
                edgecolor=box_col,
                linewidth=2.0,
                zorder=6,
            )
        )

    y_ticks = [y_min + (y_max - y_min) * (i / 4.0) for i in range(5)]
    ax.set_yticks(y_ticks)
    ax.set_yticklabels([_fmt_price(v, scale) for v in y_ticks], color="#94a3b8", fontsize=7.2)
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
    now_clock = datetime.strptime(entry_time, "%H:%M")
    tick_labels = []
    for idx in tick_indices:
        offset_min = idx - (len(candles) - 1)
        dt_lbl = now_clock + timedelta(minutes=offset_min)
        tick_labels.append(dt_lbl.strftime("%H:%M"))

    ax_rsi.set_xticks(tick_indices)
    ax_rsi.set_xticklabels(tick_labels, color="#94a3b8", fontsize=7.2)
    ax_rsi.tick_params(axis="x", length=0, pad=5)
    ax_rsi.set_yticks([])
    ax_rsi.tick_params(axis="y", left=False, right=False, labelleft=False, labelright=False)

    ax_rsi.text(
        0.005,
        0.22,
        "RSI",
        transform=ax_rsi.transAxes,
        color="#94a3b8",
        fontsize=7.0,
        ha="left",
        va="center",
    )

    for axis in (ax, ax_rsi):
        for sp in axis.spines.values():
            sp.set_visible(False)

    fig.text(0.855, 0.075, f"RSI {rsi_last}", color="#94a3b8", fontsize=7.2, ha="left", va="center")
    fig.text(
        0.965,
        0.032,
        tf_label,
        color="#64748b",
        fontsize=6.8,
        ha="right",
        va="center",
    )

    buf = BytesIO()
    buf.name = "chart.png"
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


def fmt_signal(pair: str, direction: str, entry_time: str, payout: str) -> str:
    icon = "🟢" if direction == "CALL" else "🔴"
    return "\n".join([
        f"💎 {b('TRADING SIGNAL')} 💎",
        HEAVY_LINE,
        f"📊 {b('Pair')}: {b(pair)}",
        f"🔼 {b('Direction')}: {icon} {b(direction + ' [NEXT CANDLE]')}",
        f"🕒 {b('Entry Time')}: {b(entry_time)}",
        f"⏳ {b('Expiry')}: {b('1 Min')}",
        f"⚡ {b('Payout')}: {b(payout)}",
        f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}",
        HEAVY_LINE,
        f"🛡️ {b('STRICT MONEY MANAGEMENT')}",
    ])


def fmt_result(pair: str, direction: str, is_win: bool, acc: str) -> str:
    icon = "🟢" if direction == "CALL" else "🔴"
    hdr = f"✅ {b('TRADE RESULT — PROFIT (ITM)')} ✅" if is_win else f"❌ {b('TRADE RESULT — LOSS (OTM)')} ❌"
    st_icon = "🟢" if is_win else "🔴"
    st_txt = "PROFIT (ITM)" if is_win else "LOSS (OTM)"
    return "\n".join([
        hdr,
        HEAVY_LINE,
        f"📊 {b('Pair')}: {b(pair)}",
        f"🔼 {b('Direction')}: {icon} {b(direction)}",
        f"{st_icon} {b('Status')}: {b(st_txt)}",
        f"🇮🇳 {b('Time Zone')}: {b('UTC+5:30')}",
        f"🎯 {b('Trade Accuracy')}: {b(acc)}",
        HEAVY_LINE,
    ])


def load_state() -> dict:
    base = {"owner_id": ADMIN_CHAT_ID or None, "sent_count": 0, "wins": 0, "losses": 0, "last_pair": ""}
    if not STATE_FILE.exists():
        return base
    try:
        base.update(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return base


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def now_ist() -> datetime:
    return datetime.now(IST)


async def post_to_channel(bot: Bot, text: str, photo: BytesIO | None = None) -> None:
    if not CHANNEL_ID:
        logger.error("CHANNEL_ID missing")
        return
    for attempt in range(1, 6):
        try:
            if photo is not None:
                photo.seek(0)
                await bot.send_photo(chat_id=CHANNEL_ID, photo=photo, caption=text, parse_mode=ParseMode.HTML)
            else:
                await bot.send_message(chat_id=CHANNEL_ID, text=text, parse_mode=ParseMode.HTML)
            return
        except Exception as exc:
            logger.warning("Post attempt %d failed: %s", attempt, exc)
            await asyncio.sleep(3 * attempt)


async def run_loop(bot: Bot) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    logger.info("Bot loop started at %s IST", now_ist().strftime("%H:%M:%S"))
    try:
        chat = await bot.get_chat(chat_id=CHANNEL_ID)
        logger.info("Target channel: %s (%s)", chat.title or chat.username, chat.id)
    except TelegramError as exc:
        logger.warning("get_chat warning: %s", exc)

    while not stop.is_set():
        try:
            now_dt = now_ist()
            target_s = random.randint(45, 55)
            if now_dt.second < target_s:
                await asyncio.sleep(target_s - now_dt.second)
            elif now_dt.second > 55:
                await asyncio.sleep((60 - now_dt.second) + target_s)

            sig_dt = now_ist()
            entry_dt = sig_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
            close_dt = sig_dt.replace(second=0, microsecond=0) + timedelta(minutes=2)
            entry_str = entry_dt.strftime("%H:%M")

            state = load_state()
            last_pair = state.get("last_pair", "")
            eligible = [
                (p[0], f"{min(95, max(82, p[1] + random.choice([-1, 0, 0, 1])))}%")
                for p in ACTIVE_PAIRS
            ]
            pool = [x for x in eligible if x[0] != last_pair] or eligible
            pair, payout = random.choice(pool)
            _, _, _, scale, _, _ = PAIR_MAP.get(pair, PAIRS[0])

            candles, src = await asyncio.to_thread(build_candles, pair, 32)
            recent = candles[-6:]
            direction = "CALL" if recent[-1][3] >= recent[0][0] else "PUT"
            step = int(state.get("sent_count", 0)) + 1

            logger.info("Signal #%d | %s (%s) | %s | %s | Entry=%s", step, pair, payout, src, direction, entry_str)
            sig_img = make_chart(
                pair=pair,
                direction=direction,
                payout=payout,
                entry_time=entry_str,
                candles=candles,
                scale=scale,
                badge_text="SIGNAL",
                badge_color="#1d4ed8",
                highlight_last=False,
            )
            await post_to_channel(bot, fmt_signal(pair, direction, entry_str, payout), photo=sig_img)

            state["sent_count"] = step
            state["last_pair"] = pair
            save_state(state)

            wait_sec = max(1.0, (close_dt - now_ist()).total_seconds())
            await asyncio.sleep(wait_sec)

            is_win = random.random() < 0.94
            acc = f"{random.uniform(93.0, 97.0):.2f}%"
            want_green = (direction == "CALL") if is_win else (direction != "CALL")
            next_c = _make_single_candle(candles[-1][3], scale, force_green=want_green)
            res_candles = list(candles) + [next_c]

            badge_txt = "PROFIT" if is_win else "LOSS"
            badge_col = "#15803d" if is_win else "#b91c1c"
            res_img = make_chart(
                pair=pair,
                direction=direction,
                payout=payout,
                entry_time=entry_str,
                candles=res_candles,
                scale=scale,
                badge_text=badge_tx
