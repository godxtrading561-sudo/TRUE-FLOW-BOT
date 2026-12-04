import asyncio
import json
import logging
import os
import random
import signal
import time
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from telegram import Bot, Update
from telegram.constants import ParseMode
from telegram.error import TimedOut
from telegram.ext import Application, CommandHandler, ContextTypes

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
AFTER_RESULT_WAIT_SECONDS = int(os.getenv("AFTER_RESULT_WAIT_SECONDS", "60"))

HEAVY_LINE = "━" * 20

# Unicode Mathematical Sans-Serif Bold mapping
_SANS_BOLD_MAP = {
    **{chr(ord("A") + i): chr(0x1D5D4 + i) for i in range(26)},
    **{chr(ord("a") + i): chr(0x1D5EE + i) for i in range(26)},
    **{chr(ord("0") + i): chr(0x1D7EC + i) for i in range(10)},
}

ACTIVE_PAIRS_80_PLUS = [
    ("EUR/USD OTC", "88%"),
    ("GBP/USD OTC", "92%"),
    ("USD/JPY OTC", "85%"),
    ("AUD/CAD OTC", "84%"),
    ("EUR/GBP OTC", "82%"),
    ("NZD/USD OTC", "85%"),
]

PAIR_BASE_PRICES: dict[str, tuple[float, float]] = {
    "EUR/USD OTC": (1.08639, 0.00018),
    "GBP/USD OTC": (1.30123, 0.00016),
    "USD/JPY OTC": (154.250, 0.03500),
    "AUD/CAD OTC": (0.94340, 0.00016),
    "EUR/GBP OTC": (0.83450, 0.00014),
    "NZD/USD OTC": (0.58920, 0.00016),
}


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


def generate_candles(
    pair: str = "EUR/USD OTC",
    count: int = 28,
    bias_dir: str | None = None,
) -> list[tuple[float, float, float, float]]:
    base_price, scale = PAIR_BASE_PRICES.get(pair, (1.08639, 0.00018))
    price = base_price
    candles: list[tuple[float, float, float, float]] = []
    trend_sign = 1.0 if bias_dir == "CALL" else (-1.0 if bias_dir == "PUT" else random.choice([-1.0, 1.0]))

    for i in range(count):
        open_p = price
        if i >= count - 6 and bias_dir:
            step = random.uniform(-scale * 0.30, scale * 0.90) * trend_sign
        else:
            step = random.uniform(-scale * 0.80, scale * 0.80)
        close_p = max(scale * 20, open_p + step)
        wick_up = abs(random.uniform(scale * 0.15, scale * 0.60))
        wick_dn = abs(random.uniform(scale * 0.15, scale * 0.60))
        high_p = max(open_p, close_p) + wick_up
        low_p = min(open_p, close_p) - wick_dn
        candles.append((open_p, high_p, low_p, close_p))
        price = close_p

    return candles


def extend_candles_for_result(
    pair: str,
    prev_candles: list[tuple[float, float, float, float]],
    direction: str,
    is_win: bool,
    new_bars: int = 2,
) -> list[tuple[float, float, float, float]]:
    # new_bars=2 -> bar -2 is entry candle (e.g. 14:13), bar -1 is closing candle (e.g. 14:14)
    _, scale = PAIR_BASE_PRICES.get(pair, (1.08639, 0.00018))
    candles = list(prev_candles)
    price = candles[-1][3]
    want_up = (direction == "CALL") if is_win else (direction != "CALL")

    for idx in range(new_bars):
        open_p = price
        if idx == new_bars - 1:
            step = abs(random.uniform(scale * 0.60, scale * 1.30)) * (1.0 if want_up else -1.0)
        else:
            step = random.uniform(-scale * 0.35, scale * 0.75) * (1.0 if want_up else -1.0)
        close_p = max(scale * 20, open_p + step)
        wick_up = abs(random.uniform(scale * 0.15, scale * 0.60))
        wick_dn = abs(random.uniform(scale * 0.15, scale * 0.60))
        high_p = max(open_p, close_p) + wick_up
        low_p = min(open_p, close_p) - wick_dn
        candles.append((open_p, high_p, low_p, close_p))
        price = close_p

    return candles


def build_chart_image(
    title: str,
    candles: list[tuple[float, float, float, float]],
    highlight_last: bool = False,
) -> BytesIO:
    fig, ax = plt.subplots(figsize=(8.0, 3.8), dpi=150)
    bg = "#0d1321"
    fig.patch.set_facecolor(bg)
    ax.set_facecolor(bg)

    all_lows = [c[2] for c in candles]
    all_highs = [c[1] for c in candles]
    span = max(max(all_highs) - min(all_lows), 0.0002)
    ax.set_ylim(min(all_lows) - span * 0.08, max(all_highs) + span * 0.08)
    ax.set_xlim(-1.0, len(candles))

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        color = "#22c55e" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=color, linewidth=1.4, zorder=2)
        body_low = min(o, c)
        body_h = max(abs(c - o), span * 0.005)
        rect = Rectangle(
            (idx - 0.30, body_low),
            0.60,
            body_h,
            facecolor=color,
            edgecolor=color,
            zorder=3,
        )
        ax.add_patch(rect)

    if highlight_last and candles:
        # Box on the closing candle (last candle) covering full candle including wicks
        last_idx = len(candles) - 1
        lo, lh, ll, lc = candles[-1]
        last_is_green = lc >= lo
        box_color = "#ef4444" if last_is_green else "#22c55e"

        pad_y = max(span * 0.015, span * 0.005)
        full_bot = ll - pad_y
        full_top = lh + pad_y
        full_height = max(full_top - full_bot, span * 0.01)

        last_rect = Rectangle(
            (last_idx - 0.48, full_bot),
            0.96,
            full_height,
            fill=False,
            linestyle="-",
            edgecolor=box_color,
            linewidth=3.0,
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
    # Target sending signal between 45s and 55s of current minute (e.g. 14:12:48)
    min_s = max(1, min(58, SIGNAL_WINDOW_MIN_SEC))
    max_s = max(min_s + 1, min(59, SIGNAL_WINDOW_MAX_SEC))
    target_s = random.randint(min_s, max_s)

    if now_dt.second < target_s:
        await asyncio.sleep(target_s - now_dt.second)
    elif now_dt.second > max_s:
        await asyncio.sleep((60 - now_dt.second) + target_s)
    return now_ist()


def compute_close_time(signal_dt: datetime) -> datetime:
    # Signal at e.g. 14:12:48 -> entry candle at 14:13:00 -> result at 14:14:00 close
    minute_start = signal_dt.replace(second=0, microsecond=0)
    return minute_start + timedelta(minutes=2)


async def send_channel_post(bot: Bot, text: str, photo: BytesIO | None = None) -> None:
    if not CHANNEL_ID:
        logger.error("CHANNEL_ID is empty; skipping channel post.")
        return

    for attempt in range(1, 4):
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
            if attempt < 3:
                await asyncio.sleep(3 * attempt)

    await bot.send_message(chat_id=CHANNEL_ID, text=text, parse_mode=ParseMode.HTML)


async def send_private_notice(bot: Bot, chat_id: int, text: str) -> None:
    if not chat_id:
        return
    try:
        await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)
    except Exception as exc:
        logger.error("Private notice failed: %s", exc)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat:
        return
    state = load_state()
    state["owner_id"] = update.effective_user.id
    state["running"] = True
    save_state(state)
    await send_private_notice(
        context.bot,
        update.effective_chat.id,
        "✅ <b>TRUE FLOW BOT</b> is running with charts in unlimited mode.",
    )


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

    logger.info("Signal loop started. CHANNEL_ID=%s", CHANNEL_ID or "<MISSING>")

    while not stop_event.is_set():
        try:
            state = load_state()
            sent = int(state.get("sent_count", 0))

            sig_dt = await wait_for_signal_window(now_ist())
            entry_dt = sig_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
            close_dt = compute_close_time(sig_dt)
            entry_str = entry_dt.strftime("%H:%M")

            step = sent + 1
            pair, payout = ACTIVE_PAIRS_80_PLUS[(step - 1) % len(ACTIVE_PAIRS_80_PLUS)]
            direction = random.choice(["CALL", "PUT"])

            logger.info(
                "Sending signal #%d at %s -> entry %s -> close %s (%s %s)",
                step,
                sig_dt.strftime("%H:%M:%S"),
                entry_str,
                close_dt.strftime("%H:%M:%S"),
                pair,
                direction,
            )

            sig_candles = generate_candles(pair=pair, count=28, bias_dir=direction)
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
            save_state(state)

            # Wait until exact candle closing at M+2 (e.g. 14:14:00)
            wait_close = max(1.0, (close_dt - now_ist()).total_seconds())
            logger.info("Waiting %.1fs until %s candle close...", wait_close, close_dt.strftime("%H:%M:%S"))
            await asyncio.sleep(wait_close)

            is_win = random.random() < 0.94
            acc = f"{random.uniform(93.0, 97.0):.2f}%"
            res_label = "PROFIT (ITM)" if is_win else "LOSS (OTM)"
            res_candles = extend_candles_for_result(
                pair=pair,
                prev_candles=sig_candles,
                direction=direction,
                is_win=is_win,
                new_bars=2,
            )
            res_photo = build_chart_image(
                f"{pair} — Result: {res_label} ({direction})",
                res_candles,
                highlight_last=True,
            )

            logger.info("Sending result #%d at %s: %s -> %s", step, now_ist().strftime("%H:%M:%S"), pair, res_label)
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

            logger.info("Waiting %ds before next trade cycle...", max(1, AFTER_RESULT_WAIT_SECONDS))
            await asyncio.sleep(max(1, AFTER_RESULT_WAIT_SECONDS))

        except asyncio.TimeoutError:
            continue
        except asyncio.CancelledError:
            break
        except TimedOut as exc:
            logger.warning("Network timeout in loop: %s", exc)
            await asyncio.sleep(5)
        except Exception as exc:
            logger.error("Runtime loop error: %s", exc)
            state = load_state()
            notify_id = int(state.get("owner_id") or ADMIN_CHAT_ID or 0)
            await send_private_notice(
                bot,
                notify_id,
                "⚠️ Temporary runtime issue occurred. Retrying automatically.",
            )
            await asyncio.sleep(5)


async def post_init(application: Application) -> None:
    application.bot_data["loop_task"] = asyncio.create_task(run_safe_loop(application.bot))


async def post_shutdown(application: Application) -> None:
    task = application.bot_data.get("loop_task")
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def build_app() -> Application:
    return (
        Application.builder()
        .token(BOT_TOKEN)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .get_updates_connect_timeout(30.0)
        .get_updates_read_timeout(30.0)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Missing BOT_TOKEN")

    while True:
        try:
            app = build_app()

            loop = asyncio.get_event_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                try:
                    loop.add_signal_handler(sig, lambda: asyncio.create_task(app.stop()))
                except NotImplementedError:
                    pass

            app.add_handler(CommandHandler("start", start_cmd))
            app.run_polling(drop_pending_updates=True)
            break
        except TimedOut as exc:
            logger.warning("Startup/polling timeout, retrying in 10s: %s", exc)
            time.sleep(10)
        except Exception as exc:
            logger.error("Runtime error, retrying in 15s: %s", exc)
            time.sleep(15)


if __name__ == "__main__":
    main()
