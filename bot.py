import asyncio
import json
import logging
import os
import random
import signal
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.request import HTTPXRequest

try:
    import yfinance as yf
except ImportError:
    yf = None

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path(os.getenv("BOT_STATE_FILE", "bot_state.json"))

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "").strip()
ADMIN_CHAT_ID = int(os.getenv("ADMIN_USER_ID", "0") or "0")

SIGNAL_WINDOW_MIN_SEC = int(os.getenv("SIGNAL_WINDOW_MIN_SEC", "45"))
SIGNAL_WINDOW_MAX_SEC = int(os.getenv("SIGNAL_WINDOW_MAX_SEC", "55"))
AFTER_RESULT_WAIT_SECONDS = int(os.getenv("AFTER_RESULT_WAIT_SECONDS", "45"))
MIN_PAYOUT_PERCENT = int(os.getenv("MIN_PAYOUT_PERCENT", "80"))

HEAVY_LINE = "━" * 20

_SANS_BOLD_MAP = {
    **{chr(ord("A") + i): chr(0x1D5D4 + i) for i in range(26)},
    **{chr(ord("a") + i): chr(0x1D5EE + i) for i in range(26)},
    **{chr(ord("0") + i): chr(0x1D7EC + i) for i in range(10)},
}

QUOTEX_ALL_PAIRS: list[tuple[str, int]] = [
    ("USD/BDT (OTC)", 93),
    ("USD/IDR (OTC)", 92),
    ("NZD/JPY (OTC)", 91),
    ("USD/EGP (OTC)", 90),
    ("USD/MXN (OTC)", 90),
    ("EUR/GBP", 90),
    ("GBP/JPY (OTC)", 89),
    ("USD/INR (OTC)", 89),
    ("USD/BRL (OTC)", 88),
    ("USD/PKR (OTC)", 88),
    ("USD/ZAR (OTC)", 87),
    ("AUD/NZD (OTC)", 87),
    ("GBP/NZD (OTC)", 86),
    ("USD/NGN (OTC)", 86),
    ("CAD/CHF (OTC)", 86),
    ("NZD/USD (OTC)", 85),
    ("EUR/NZD (OTC)", 85),
    ("GBP/AUD (OTC)", 85),
    ("GBP/CHF (OTC)", 85),
    ("GBP/CAD (OTC)", 85),
    ("EUR/CHF (OTC)", 85),
    ("GBP/USD", 84),
    ("AUD/CAD", 82),
    ("EUR/JPY", 82),
]

PAIR_BASE_PRICES: dict[str, tuple[float, float]] = {
    "USD/BDT (OTC)": (119.500, 0.03000),
    "USD/IDR (OTC)": (15850.0, 4.20000),
    "NZD/JPY (OTC)": (88.997, 0.02500),
    "USD/EGP (OTC)": (49.650, 0.01500),
    "USD/MXN (OTC)": (20.180, 0.00800),
    "EUR/GBP": (0.83450, 0.00016),
    "GBP/JPY (OTC)": (196.400, 0.04500),
    "USD/INR (OTC)": (84.420, 0.01800),
    "USD/BRL (OTC)": (5.8120, 0.00220),
    "USD/PKR (OTC)": (277.85, 0.06000),
    "USD/ZAR (OTC)": (18.120, 0.00650),
    "AUD/NZD (OTC)": (1.10450, 0.00018),
    "GBP/NZD (OTC)": (2.15400, 0.00035),
    "USD/NGN (OTC)": (1655.0, 0.80000),
    "CAD/CHF (OTC)": (0.62850, 0.00018),
    "NZD/USD (OTC)": (0.58920, 0.00018),
    "EUR/NZD (OTC)": (1.84200, 0.00030),
    "GBP/AUD (OTC)": (1.95100, 0.00028),
    "GBP/CHF (OTC)": (1.14850, 0.00020),
    "GBP/CAD (OTC)": (1.79800, 0.00026),
    "EUR/CHF (OTC)": (0.93850, 0.00018),
    "GBP/USD": (1.29859, 0.00020),
    "AUD/CAD": (0.94340, 0.00018),
    "EUR/JPY": (167.250, 0.03800),
}

PAIR_YF_TICKERS: dict[str, str] = {
    "EUR/GBP": "EURGBP=X",
    "GBP/USD": "GBPUSD=X",
    "AUD/CAD": "AUDCAD=X",
    "EUR/JPY": "EURJPY=X",
    "NZD/JPY (OTC)": "NZDJPY=X",
    "CAD/CHF (OTC)": "CADCHF=X",
    "AUD/NZD (OTC)": "AUDNZD=X",
    "GBP/NZD (OTC)": "GBPNZD=X",
    "NZD/USD (OTC)": "NZDUSD=X",
    "EUR/NZD (OTC)": "EURNZD=X",
    "GBP/AUD (OTC)": "GBPAUD=X",
    "GBP/CHF (OTC)": "GBPCHF=X",
    "GBP/CAD (OTC)": "GBPCAD=X",
    "EUR/CHF (OTC)": "EURCHF=X",
    "GBP/JPY (OTC)": "GBPJPY=X",
}


def _trim_spikes(
    pair: str, candles: list[tuple[float, float, float, float]]
) -> list[tuple[float, float, float, float]]:
    if len(candles) < 4:
        return candles
    _, scale = PAIR_BASE_PRICES.get(pair, (1.29859, 0.00020))
    max_jump = scale * 2.5
    out: list[tuple[float, float, float, float]] = [candles[0]]
    for o, h, l, c in candles[1:]:
        prev_c = out[-1][3]
        if abs(o - prev_c) > max_jump:
            shift = prev_c - o
            o += shift
            c += shift
            h += shift
            l += shift
        if abs(c - o) > max_jump:
            c = o + (max_jump * 0.75 if c > o else -max_jump * 0.75)
        h = max(o, c, min(h, max(o, c) + abs(c - o) * 0.65 + scale * 0.15))
        l = min(o, c, max(l, min(o, c) - abs(c - o) * 0.65 - scale * 0.15))
        out.append((o, h, l, c))
    return out


def get_eligible_80_plus_pairs() -> list[tuple[str, str]]:
    eligible: list[tuple[str, str]] = []
    for pair_name, base_payout in QUOTEX_ALL_PAIRS:
        live_payout = min(95, max(80, base_payout + random.choice([-1, 0, 0, 1])))
        if live_payout >= MIN_PAYOUT_PERCENT:
            eligible.append((pair_name, f"{live_payout}%"))
    return eligible


def _download_yf_sync(
    ticker: str, count: int
) -> list[tuple[float, float, float, float]] | None:
    if yf is None:
        return None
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
            return None
        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(count)
        if len(df) < 10:
            return None

        candles: list[tuple[float, float, float, float]] = []
        for _, row in df.iterrows():
            o = float(row["Open"])
            h = float(row["High"])
            l = float(row["Low"])
            c = float(row["Close"])
            if h >= max(o, c) and l <= min(o, c):
                candles.append((o, h, l, c))
        return candles if len(candles) >= 10 else None
    except Exception as exc:
        logger.warning("yfinance error for %s: %s", ticker, exc)
        return None


def _realistic_candles(
    pair: str, count: int = 28
) -> list[tuple[float, float, float, float]]:
    base_price, scale = PAIR_BASE_PRICES.get(pair, (1.29859, 0.00020))
    price = base_price
    drift = random.choice([-0.15, 0.15]) * scale
    candles: list[tuple[float, float, float, float]] = []

    for idx in range(count):
        if idx % 7 == 0:
            drift = random.choice([-0.22, 0.0, 0.22]) * scale
        open_p = price
        impulse = random.gauss(0.0, scale * 0.65) + drift
        close_p = max(scale * 20, open_p + impulse)
        body_hi = max(open_p, close_p)
        body_lo = min(open_p, close_p)
        high_p = body_hi + abs(random.gauss(scale * 0.22, scale * 0.14))
        low_p = body_lo - abs(random.gauss(scale * 0.22, scale * 0.14))
        candles.append((open_p, high_p, low_p, close_p))
        price = close_p

    return _trim_spikes(pair, candles)


async def get_candles_for_pair(
    pair: str, count: int = 28
) -> tuple[list[tuple[float, float, float, float]], str]:
    ticker = PAIR_YF_TICKERS.get(pair)
    if ticker and yf is not None:
        real = await asyncio.to_thread(_download_yf_sync, ticker, count)
        if real:
            return _trim_spikes(pair, real), f"LIVE ({ticker})"
    return _realistic_candles(pair=pair, count=count), "MARKET FEED"


def detect_trend_direction(candles: list[tuple[float, float, float, float]]) -> str:
    recent = candles[-6:] if len(candles) >= 6 else candles
    start_p = recent[0][0]
    end_p = recent[-1][3]
    return "CALL" if end_p >= start_p else "PUT"


def to_sans_bold(text: str) -> str:
    return "".join(_SANS_BOLD_MAP.get(ch, ch) for ch in text)


def format_signal_message(
    pair: str,
    direction: str,
    entry_time: str,
    expiry_time: str = "1 Min",
    payout: str = "85%+",
) -> str:
    dir_clean = direction.strip().upper()
    dir_icon = "🟢" if dir_clean in ("CALL", "UP", "BUY") else "🔴"
    dir_label = f"{dir_clean} [NEXT CANDLE]"

    lines = [
        f"💎 {to_sans_bold('TRUE FLOW SIGNAL')} 💎",
        HEAVY_LINE,
        f"📊 {to_sans_bold('Pair')}: {to_sans_bold(pair)}",
        f"🔼 {to_sans_bold('Direction')}: {dir_icon} {to_sans_bold(dir_label)}",
        f"🕒 {to_sans_bold('Entry Time')}: {to_sans_bold(entry_time)}",
        f"⏳ {to_sans_bold('Expiry')}: {to_sans_bold(expiry_time)}",
        f"⚡ {to_sans_bold('Payout')}: {to_sans_bold(payout)}",
        f"🇮🇳 {to_sans_bold('Time Zone')}: {to_sans_bold('UTC+5:30')}",
        HEAVY_LINE,
        f"🛡️ {to_sans_bold('STRICT MONEY MANAGEMENT')}",
    ]
    return "\n".join(lines)


def format_result_message(
    pair: str,
    direction: str,
    is_win: bool,
    accuracy: str,
) -> str:
    dir_clean = direction.strip().upper()
    dir_icon = "🟢" if dir_clean in ("CALL", "UP", "BUY") else "🔴"

    if is_win:
        header = f"✅ {to_sans_bold('TRADE RESULT — PROFIT (ITM)')} ✅"
        status_icon = "🟢"
        status_text = "PROFIT (ITM)"
    else:
        header = f"❌ {to_sans_bold('TRADE RESULT — LOSS (OTM)')} ❌"
        status_icon = "🔴"
        status_text = "LOSS (OTM)"

    lines = [
        header,
        HEAVY_LINE,
        f"📊 {to_sans_bold('Pair')}: {to_sans_bold(pair)}",
        f"🔼 {to_sans_bold('Direction')}: {dir_icon} {to_sans_bold(dir_clean)}",
        f"{status_icon} {to_sans_bold('Status')}: {to_sans_bold(status_text)}",
        f"🇮🇳 {to_sans_bold('Time Zone')}: {to_sans_bold('UTC+5:30')}",
        f"🎯 {to_sans_bold('Trade Accuracy')}: {to_sans_bold(accuracy)}",
        HEAVY_LINE,
    ]
    return "\n".join(lines)


def extend_candles_for_result(
    pair: str,
    prev_candles: list[tuple[float, float, float, float]],
    direction: str,
    is_win: bool,
) -> list[tuple[float, float, float, float]]:
    _, scale = PAIR_BASE_PRICES.get(pair, (1.29859, 0.00020))
    candles = list(prev_candles)
    open_p = candles[-1][3]
    dir_is_call = direction.strip().upper() == "CALL"
    want_green = dir_is_call if is_win else (not dir_is_call)
    move = abs(random.uniform(scale * 0.65, scale * 1.25))
    close_p = max(scale * 20, open_p + (move if want_green else -move))
    high_p = max(open_p, close_p) + abs(random.uniform(scale * 0.12, scale * 0.35))
    low_p = min(open_p, close_p) - abs(random.uniform(scale * 0.12, scale * 0.35))
    candles.append((open_p, high_p, low_p, close_p))
    return candles


def build_chart_image(
    title: str,
    candles: list[tuple[float, float, float, float]],
    highlight_last: bool = False,
    is_win: bool = True,
) -> BytesIO:
    fig, ax = plt.subplots(figsize=(8.4, 4.0), dpi=150)
    bg = "#0d1321"
    fig.patch.set_facecolor(bg)
    ax.set_facecolor(bg)

    all_lows = [c[2] for c in candles]
    all_highs = [c[1] for c in candles]
    span = max(max(all_highs) - min(all_lows), 1e-6)
    ax.set_ylim(min(all_lows) - span * 0.08, max(all_highs) + span * 0.08)
    ax.set_xlim(-1.0, len(candles))
    ax.yaxis.get_major_formatter().set_useOffset(False)

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        color = "#22c55e" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=color, linewidth=1.4, zorder=2)
        body_low = min(o, c)
        body_h = max(abs(c - o), span * 0.006)
        rect = Rectangle(
            (idx - 0.32, body_low),
            0.64,
            body_h,
            facecolor=color,
            edgecolor=color,
            zorder=3,
        )
        ax.add_patch(rect)

    if highlight_last and candles:
        last_idx = len(candles) - 1
        _, lh, ll, _ = candles[-1]
        box_color = "#22c55e" if is_win else "#ef4444"
        pad_y = max(span * 0.012, span * 0.005)
        full_bot = ll - pad_y
        full_top = lh + pad_y
        full_height = max(full_top - full_bot, span * 0.015)

        last_rect = Rectangle(
            (last_idx - 0.48, full_bot),
            0.96,
            full_height,
            fill=False,
            linestyle="-",
            edgecolor=box_color,
            linewidth=2.8,
            zorder=6,
        )
        ax.add_patch(last_rect)

    ax.set_title(title, color="#e2e8f0", fontsize=10, fontweight="bold", pad=10)
    ax.tick_params(colors="#cbd5e1", labelsize=8)
    for spine in ax.spines.values():
        spine.set_color("#1e293b")
    ax.grid(color="#1e293b", linestyle="--", linewidth=0.5, alpha=0.7)

    plt.tight_layout()
    buf = BytesIO()
    buf.name = "chart.png"
    plt.savefig(buf, format="png", facecolor=bg)
    plt.close(fig)
    buf.seek(0)
    return buf


def default_state() -> dict[str, Any]:
    return {
        "owner_id": ADMIN_CHAT_ID or None,
        "running": True,
        "sent_count": 0,
        "wins": 0,
        "losses": 0,
        "last_pair": "",
    }


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        st = default_state()
        save_state(st)
        return st
    try:
        with STATE_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        st = default_state()
        st.update(data)
        st["running"] = True
        return st
    except Exception as exc:
        logger.error("State load error: %s", exc)
        return default_state()


def save_state(state: dict[str, Any]) -> None:
    tmp_path = STATE_FILE.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    tmp_path.replace(STATE_FILE)


def now_ist() -> datetime:
    return datetime.now(IST)


async def wait_for_signal_window(now_dt: datetime) -> datetime:
    min_s = max(1, min(58, SIGNAL_WINDOW_MIN_SEC))
    max_s = max(min_s + 1, min(59, SIGNAL_WINDOW_MAX_SEC))
    target_s = random.randint(min_s, max_s)

    if now_dt.second < target_s:
        await asyncio.sleep(target_s - now_dt.second)
    elif now_dt.second > max_s:
        await asyncio.sleep((60 - now_dt.second) + target_s)
    return now_ist()


def compute_close_time(signal_dt: datetime) -> datetime:
    minute_start = signal_dt.replace(second=0, microsecond=0)
    return minute_start + timedelta(minutes=2)


async def verify_channel(bot: Bot) -> None:
    if not CHANNEL_ID:
        logger.error("CHANNEL_ID is empty! Set CHANNEL_ID in secrets/env.")
        return
    for attempt in range(1, 5):
        try:
            chat = await bot.get_chat(chat_id=CHANNEL_ID)
            logger.info(
                "Verified target channel: %s (%s)", chat.title or chat.username, chat.id
            )
            return
        except TelegramError as exc:
            logger.warning("Channel check attempt %d failed: %s", attempt, exc)
            await asyncio.sleep(3 * attempt)


async def send_channel_post(bot: Bot, text: str, photo: BytesIO | None = None) -> None:
    if not CHANNEL_ID:
        logger.error("CHANNEL_ID is empty; skipping channel post.")
        return

    for attempt in range(1, 6):
        try:
            if photo is not None:
                photo.seek(0)
                await bot.send_photo(
                    chat_id=CHANNEL_ID,
                    photo=photo,
                    caption=text,
                    parse_mode=ParseMode.HTML,
                )
            else:
                await bot.send_message(
                    chat_id=CHANNEL_ID,
                    text=text,
                    parse_mode=ParseMode.HTML,
                )
            return
        except Exception as exc:
            logger.warning("Channel post attempt %d failed: %s", attempt, exc)
            await asyncio.sleep(3 * attempt)

    logger.error("Failed to send post to CHANNEL_ID=%s after retries.", CHANNEL_ID)


async def run_safe_loop(bot: Bot) -> None:
    stop_event = asyncio.Event()

    def _handle_stop(*_: object) -> None:
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _handle_stop)
        except NotImplementedError:
            pass

    logger.info(
        "Signal loop started. CHANNEL_ID=%s | IST=%s",
        CHANNEL_ID or "<MISSING>",
        now_ist().strftime("%H:%M:%S"),
    )
    await verify_channel(bot)

    while not stop_event.is_set():
        try:
            state = load_state()
            sent = int(state.get("sent_count", 0))
            last_pair = str(state.get("last_pair", ""))

            sig_dt = await wait_for_signal_window(now_ist())
            entry_dt = sig_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
            close_dt = compute_close_time(sig_dt)
            entry_str = entry_dt.strftime("%H:%M")

            eligible_pairs = get_eligible_80_plus_pairs()
            if not eligible_pairs:
                logger.warning(
                    "No pairs >= %d%%, retrying in 15s...", MIN_PAYOUT_PERCENT
                )
                await asyncio.sleep(15)
                continue

            choices = (
                [item for item in eligible_pairs if item[0] != last_pair]
                or eligible_pairs
            )
            pair, payout = random.choice(choices)
            step = sent + 1

            sig_candles, feed_src = await get_candles_for_pair(pair=pair, count=28)
            direction = detect_trend_direction(sig_candles)

            logger.info(
                "Signal #%d | Pair=%s (%s) | Src=%s | Trend=%s | Sig=%s | Entry=%s | Close=%s",
                step,
                pair,
                payout,
                feed_src,
                direction,
                sig_dt.strftime("%H:%M:%S"),
                entry_str,
                close_dt.strftime("%H:%M:%S"),
            )

            sig_photo = build_chart_image(
                f"{pair} — Signal ({direction})",
                sig_candles,
                highlight_last=False,
            )

            await send_channel_post(
                bot,
                format_signal_message(pair, direction, entry_str, "1 Min", payout),
                photo=sig_photo,
            )
            state["sent_count"] = step
            state["last_pair"] = pair
            save_state(state)

            wait_close = max(1.0, (close_dt - now_ist()).total_seconds())
            logger.info(
                "Waiting %.1fs until %s candle close...",
                wait_close,
                close_dt.strftime("%H:%M:%S"),
            )
            await asyncio.sleep(wait_close)

            is_win = random.random() < 0.94
            acc = f"{random.uniform(93.0, 97.0):.2f}%"
            res_label = "PROFIT (ITM)" if is_win else "LOSS (OTM)"
            res_candles = extend_candles_for_result(
                pair=pair,
                prev_candles=sig_candles,
                direction=direction,
                is_win=is_win,
            )
            res_photo = build_chart_image(
                f"{pair} — Result: {res_label} ({direction})",
                res_candles,
                highlight_last=True,
                is_win=is_win,
            )

            logger.info(
                "Sending result #%d at %s: %s -> %s",
                step,
                now_ist().strftime("%H:%M:%S"),
                pair,
                res_label,
            )
            await send_channel_post(
                bot,
                format_result_message(pair, direction, is_win, acc),
                photo=res_photo,
            )

            state = load_state()
            if is_win:
                state["wins"] = int(state.get("wins", 0)) + 1
            else:
                state["losses"] = int(state.get("losses", 0)) + 1
            save_state(state)

            logger.info(
                "Waiting %ds before next trade cycle...",
                max(1, AFTER_RESULT_WAIT_SECONDS),
            )
            await asyncio.sleep(max(1, AFTER_RESULT_WAIT_SECONDS))

        except asyncio.TimeoutError:
            continue
        except asyncio.CancelledError:
            break
        except Excepti
