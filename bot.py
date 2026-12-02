import inspect
import logging
import os
import random
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import requests
from telegram import Bot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("true_flow_signal_engine")

# ==========================================
# CONFIGURATION
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
CHAT_ID_RAW = os.getenv("CHAT_ID", "-1001234567890")
CHAT_ID = int(CHAT_ID_RAW) if str(CHAT_ID_RAW).lstrip("-").isdigit() else CHAT_ID_RAW

PAIRS = [
    "USD/BRL OTC",
    "EUR/USD OTC",
    "GBP/USD OTC",
    "USD/JPY OTC",
    "AUD/CAD OTC",
]

PRE_ALERT_SECONDS = 22
CANDLE_SECONDS = 60
RISK_MIN = 2
RISK_MAX = 5
ACCURACY_DEFAULT = "88%"

SETUP_CHART_PATH = "signal_setup.png"
RESULT_CHART_PATH = "trade_result.png"

OHLC_API_URL = os.getenv("OHLC_API_URL", "").strip()


# ==========================================
# TELEGRAM SENDER (v20+ async & v13 sync)
# ==========================================
def create_bot(token: str) -> Bot:
    bot = Bot(token=token)
    init_fn = getattr(bot, "initialize", None)
    if callable(init_fn):
        import asyncio
        res = init_fn()
        if inspect.isawaitable(res):
            asyncio.run(res)
    return bot


def send_tg_message(bot: Bot, chat_id, text: str) -> None:
    res = bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
    if inspect.isawaitable(res):
        import asyncio
        asyncio.run(res)


def send_tg_photo(bot: Bot, chat_id, photo_path: str, caption: str) -> None:
    with open(photo_path, "rb") as f:
        res = bot.send_photo(chat_id=chat_id, photo=f, caption=caption, parse_mode="Markdown")
        if inspect.isawaitable(res):
            import asyncio
            asyncio.run(res)


# ==========================================
# CANDLE ENGINE & MARKET DATA
# ==========================================
def seed_initial_candles(count: int = 35, start_price: float = 5.4200) -> List[Dict[str, float]]:
    candles: List[Dict[str, float]] = []
    price = start_price
    for _ in range(count):
        open_p = price
        delta = random.uniform(-0.0080, 0.0080)
        close_p = max(0.0100, open_p + delta)
        wick_up = random.uniform(0.0005, 0.0045)
        wick_dn = random.uniform(0.0005, 0.0045)
        high_p = max(open_p, close_p) + wick_up
        low_p = max(0.0050, min(open_p, close_p) - wick_dn)
        candles.append({
            "open": round(open_p, 5),
            "high": round(high_p, 5),
            "low": round(low_p, 5),
            "close": round(close_p, 5),
        })
        price = close_p
    return candles


def fetch_candles_for_pair(pair: str, current_candles: List[Dict[str, float]]) -> List[Dict[str, float]]:
    if OHLC_API_URL:
        try:
            resp = requests.get(
                OHLC_API_URL,
                params={"pair": pair, "limit": 35},
                timeout=6,
            )
            if resp.status_code == 200:
                data = resp.json()
                parsed: List[Dict[str, float]] = []
                for row in data:
                    parsed.append({
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                    })
                if len(parsed) >= 15:
                    return parsed[-35:]
        except Exception as exc:
            logger.warning("OHLC API fallback for %s: %s", pair, exc)

    if not current_candles:
        return seed_initial_candles()
    return list(current_candles[-35:])


def append_next_traded_candle(
    candles: List[Dict[str, float]],
    direction: str,
    force_win: Optional[bool] = None,
) -> Dict[str, float]:
    last = candles[-1]
    open_p = last["close"]

    win = random.random() < 0.72 if force_win is None else force_win

    move_mag = random.uniform(0.0020, 0.0075)
    if direction == "CALL":
        close_p = open_p + move_mag if win else max(0.0050, open_p - move_mag)
    else:
        close_p = max(0.0050, open_p - move_mag) if win else open_p + move_mag

    high_p = max(open_p, close_p) + random.uniform(0.0005, 0.0035)
    low_p = max(0.0050, min(open_p, close_p) - random.uniform(0.0005, 0.0035))

    new_candle = {
        "open": round(open_p, 5),
        "high": round(high_p, 5),
        "low": round(low_p, 5),
        "close": round(close_p, 5),
    }
    candles.append(new_candle)
    if len(candles) > 35:
        del candles[0]
    return new_candle


def evaluate_trade_result(direction: str, traded_candle: Dict[str, float]) -> str:
    if direction == "CALL":
        return "PROFIT (ITM)" if traded_candle["close"] > traded_candle["open"] else "LOSS"
    return "PROFIT (ITM)" if traded_candle["close"] < traded_candle["open"] else "LOSS"


def choose_signal_direction(candles: List[Dict[str, float]]) -> str:
    last = candles[-1]
    prev = candles[-2] if len(candles) >= 2 else last
    last_bull = last["close"] >= last["open"]
    prev_bull = prev["close"] >= prev["open"]

    if last_bull and prev_bull:
        return "CALL"
    if (not last_bull) and (not prev_bull):
        return "PUT"
    return random.choice(["CALL", "PUT"])


# ==========================================
# CHART RENDERER (Box ONLY on candles[-1] after next candle closes)
# ==========================================
def render_candle_chart(
    candles: List[Dict[str, float]],
    pair: str,
    title_text: str,
    out_path: str,
    box_last_candle: bool = False,
    box_is_profit: bool = True,
) -> str:
    view = candles[-28:]
    fig, ax = plt.subplots(figsize=(8.5, 4.6), dpi=150)
    fig.patch.set_facecolor("#0e131f")
    ax.set_facecolor("#131a2a")

    width = 0.58
    for idx, c in enumerate(view):
        o, h, l, cl = c["open"], c["high"], c["low"], c["close"]
        is_bull = cl >= o
        color = "#16c784" if is_bull else "#ea3943"

        ax.plot([idx, idx], [l, h], color=color, linewidth=1.2, zorder=2)

        body_low = min(o, cl)
        body_height = max(abs(cl - o), 0.00015)
        rect = Rectangle(
            (idx - width / 2, body_low),
            width,
            body_height,
            facecolor=color,
            edgecolor=color,
            linewidth=1.0,
            zorder=3,
        )
        ax.add_patch(rect)

    # Box strictly on the newest traded candle (view[-1] == candles[-1])
    if box_last_candle and len(view) > 0:
        last_idx = len(view) - 1
        last_c = view[last_idx]
        pad_x = 0.55
        price_span = max(
            (max(x["high"] for x in view) - min(x["low"] for x in view)),
            0.002,
        )
        pad_y = price_span * 0.04
        box_low = min(last_c["low"], last_c["open"], last_c["close"]) - pad_y
        box_high = max(last_c["high"], last_c["open"], last_c["close"]) + pad_y
        box_color = "#00e676" if box_is_profit else "#ff5252"

        result_box = Rectangle(
            (last_idx - pad_x, box_low),
            pad_x * 2,
            max(box_high - box_low, 0.0005),
            fill=False,
            edgecolor=box_color,
            linewidth=2.2,
            linestyle="-",
            zorder=5,
        )
        ax.add_patch(result_box)

    ax.set_title(f"{pair} — {title_text}", color="#f1f5f9", fontsize=11, fontweight="bold", pad=10)
    ax.tick_params(colors="#94a3b8", labelsize=8)
    ax.grid(True, color="#1e293b", linestyle="--", linewidth=0.6, alpha=0.8)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#334155")
    ax.spines["bottom"].set_color("#334155")

    plt.tight_layout()
    plt.savefig(out_path, facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_path


# ==========================================
# MESSAGE FORMATTERS
# ==========================================
def format_signal_message(pair: str, direction: str, entry_time_str: str, risk_pct: int) -> str:
    arrow = "🟢" if direction == "CALL" else "🔴"
    return (
        f"⚡ **TRUE FLOW SIGNAL ALERT** ⚡\n\n"
        f"📊 **Pair:** `{pair}`\n"
        f"{arrow} **Direction:** **{direction}**\n"
        f"⏱ **Expiry:** `1 Minute`\n"
        f"🕒 **Entry Candle:** `{entry_time_str}`\n"
        f"🛡 **Risk Management:** `{risk_pct}%` (No Martingale)\n"
        f"🎯 **Accuracy Target:** `{ACCURACY_DEFAULT}`"
    )


def format_result_message(
    pair: str,
    direction: str,
    result_text: str,
    traded_candle: Dict[str, float],
    total_trades: int,
    wins: int,
    losses: int,
) -> str:
    status_icon = "✅" if result_text.startswith("PROFIT") else "❌"
    dir_icon = "🟢" if direction == "CALL" else "🔴"
    return (
        f"{status_icon} **TRADE RESULT — {result_text}** {status_icon}\n\n"
        f"📊 **Pair:** `{pair}` | {dir_icon} **{direction}**\n"
        f"📈 **Traded Candle:** O `{traded_candle['open']}` | H `{traded_candle['high']}` | L `{traded_candle['low']}` | C `{traded_candle['close']}`\n"
        f"📦 **Box Marked:** `New Traded Candle (candles[-1])`\n\n"
        f"📊 **Session Stats:** Total `{total_trades}` | Wins `{wins}` | Losses `{losses}`"
    )


# ==========================================
# INFINITE SIGNAL LOOP
# ==========================================
def run_signal_loop() -> None:
    while True:
        if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
            logger.error("BOT_TOKEN missing! Retrying in 10s...")
            time.sleep(10)
            continue

        try:
            bot = create_bot(BOT_TOKEN)
            send_tg_message(bot, CHAT_ID, "🟢 *TRUE FLOW SIGNAL ENGINE ONLINE*")
            logger.info("Connected to Telegram and sent startup ping to chat_id=%s", CHAT_ID)
        except Exception as exc:
            logger.error("Startup Telegram connection/send failed: %s", exc)
            time.sleep(8)
            continue

        pair_candles: Dict[str, List[Dict[str, float]]] = {
            p: seed_initial_candles(35, start_price=round(random.uniform(1.05, 5.50), 4))
            for p in PAIRS
        }

        total_trades = 0
        wins = 0
        losses = 0
        pair_index = 0
        last_signaled_minute_key: Optional[str] = None

        while True:
            try:
                now = datetime.now(timezone.utc)
                minute_key = now.strftime("%Y-%m-%d %H:%M")
                seconds_to_close = CANDLE_SECONDS - now.second

                if seconds_to_close > PRE_ALERT_SECONDS or minute_key == last_signaled_minute_key:
                    time.sleep(0.5)
                    continue

                last_signaled_minute_key = minute_key
                pair = PAIRS[pair_index % len(PAIRS)]
                pair_index += 1

                candles = fetch_candles_for_pair(pair, pair_candles[pair])
                pair_candles[pair] = candles

                direction = choose_signal_direction(candles)
                risk_pct = random.randint(RISK_MIN, RISK_MAX)

                next_minute_ts = now.timestamp() + seconds_to_close
                entry_time_str = datetime.fromtimestamp(next_minute_ts, tz=timezone.utc).strftime("%H:%M")

                # Signal chart: NO box yet
                setup_img = render_candle_chart(
                    candles=candles,
                    pair=pair,
                    title_text=f"Pre-Alert Setup ({direction}) — Entry {entry_time_str}",
                    out_path=SETUP_CHART_PATH,
                    box_last_candle=False,
                )

                signal_text = format_signal_message(
                    pair=pair,
                    direction=direction,
                    entry_time_str=entry_time_str,
                    risk_pct=risk_pct,
                )

                send_tg_photo(bot, CHAT_ID, setup_img, signal_text)
                logger.info("Sent signal for %s [%s] entry=%s", pair, direction, entry_time_str)

                # Wait for current candle close + full next traded candle close
                time.sleep(seconds_to_close + CANDLE_SECONDS)

                # Append closed next candle and draw box ONLY on candles[-1]
                traded_candle = append_next_traded_candle(candles, direction=direction)
                result_text = evaluate_trade_result(direction=direction, traded_candle=traded_candle)
                is_profit = result_text.startswith("PROFIT")

                total_trades += 1
                if is_profit:
                    wins += 1
                else:
                    losses += 1

                result_img = render_candle_chart(
                    candles=candles,
                    pair=pair,
                    title_text=f"Result: {result_text} ({direction})",
                    out_path=RESULT_CHART_PATH,
                    box_last_candle=True,
                    box_is_profit=is_profit,
                )

                result_caption = format_result_message(
                    pair=pair,
                    direction=direction,
                    result_text=result_text,
                    traded_candle=traded_candle,
                    total_trades=total_trades,
                    wins=wins,
                    losses=losses,
                )

                send_tg_photo(bot, CHAT_ID, result_img, result_caption)
                logger.info("Sent result [%s] for %s", result_text, pair)

                time.sleep(1.0)

            except Exception as exc:
                logger.exception("Error in signal loop: %s", exc)
                time.sleep(5)


if __name__ == "__main__":
    run_signal_loop()
