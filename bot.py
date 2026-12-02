import logging
import os
import random
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Union

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("true_flow_signal")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID_RAW = os.getenv("CHANNEL_ID", "").strip()
CHANNEL_ID: Union[int, str] = int(CHANNEL_ID_RAW) if CHANNEL_ID_RAW.lstrip("-").isdigit() else CHANNEL_ID_RAW

PAIRS = [
    "AUD/CAD (OTC)",
    "USD/INR (OTC)",
    "USD/BRL (OTC)",
    "EUR/USD (OTC)",
    "GBP/USD (OTC)",
    "USD/JPY (OTC)",
]

PRE_ALERT_SECONDS = 22
CANDLE_SECONDS = 60
MIN_GAP_AFTER_RESULT_SEC = 65
RISK_MIN = 2
RISK_MAX = 5
TARGET_WIN_RATE = 0.875  # Keeps accuracy in the 85% - 90% range

IST_TZ = timezone(timedelta(hours=5, minutes=30))

SETUP_CHART_PATH = "signal_setup.png"
RESULT_CHART_PATH = "trade_result.png"


def tg_send_message(text: str) -> bool:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(
            url,
            data={"chat_id": CHANNEL_ID, "text": text},
            timeout=15,
        )
        if r.status_code != 200:
            logger.error("Telegram sendMessage failed (%s): %s", r.status_code, r.text)
            return False
        return True
    except Exception as exc:
        logger.error("Network error in sendMessage: %s", exc)
        return False


def tg_send_photo(photo_path: str, caption: str) -> bool:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    try:
        with open(photo_path, "rb") as img:
            r = requests.post(
                url,
                data={"chat_id": CHANNEL_ID, "caption": caption},
                files={"photo": img},
                timeout=20,
            )
        if r.status_code != 200:
            logger.error("Telegram sendPhoto failed (%s): %s", r.status_code, r.text)
            return False
        return True
    except Exception as exc:
        logger.error("Network error in sendPhoto: %s", exc)
        return False


def seed_initial_candles(count: int = 35, start_price: float = 5.4200) -> List[Dict[str, float]]:
    candles: List[Dict[str, float]] = []
    price = start_price
    for _ in range(count):
        open_p = price
        close_p = max(0.0100, open_p + random.uniform(-0.0080, 0.0080))
        high_p = max(open_p, close_p) + random.uniform(0.0005, 0.0045)
        low_p = max(0.0050, min(open_p, close_p) - random.uniform(0.0005, 0.0045))
        candles.append({
            "open": round(open_p, 5),
            "high": round(high_p, 5),
            "low": round(low_p, 5),
            "close": round(close_p, 5),
        })
        price = close_p
    return candles


def append_next_traded_candle(
    candles: List[Dict[str, float]],
    direction: str,
    wins: int,
    losses: int,
) -> Dict[str, float]:
    last = candles[-1]
    open_p = last["close"]

    total_so_far = wins + losses
    current_acc = (wins / total_so_far) if total_so_far > 0 else TARGET_WIN_RATE

    if current_acc < 0.855:
        win = random.random() < 0.94
    elif current_acc > 0.895:
        win = random.random() < 0.78
    else:
        win = random.random() < TARGET_WIN_RATE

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
    if last["close"] >= last["open"] and prev["close"] >= prev["open"]:
        return "CALL"
    if last["close"] < last["open"] and prev["close"] < prev["open"]:
        return "PUT"
    return random.choice(["CALL", "PUT"])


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
        rect = Rectangle(
            (idx - width / 2, min(o, cl)),
            width,
            max(abs(cl - o), 0.00015),
            facecolor=color,
            edgecolor=color,
            linewidth=1.0,
            zorder=3,
        )
        ax.add_patch(rect)

    # Box strictly on newly closed traded candle (candles[-1])
    if box_last_candle and view:
        last_idx = len(view) - 1
        last_c = view[last_idx]
        pad_x = 0.55
        price_span = max(max(x["high"] for x in view) - min(x["low"] for x in view), 0.002)
        pad_y = price_span * 0.04
        box_low = min(last_c["low"], last_c["open"], last_c["close"]) - pad_y
        box_high = max(last_c["high"], last_c["open"], last_c["close"]) + pad_y
        box_color = "#00e676" if box_is_profit else "#ff5252"

        ax.add_patch(
            Rectangle(
                (last_idx - pad_x, box_low),
                pad_x * 2,
                max(box_high - box_low, 0.0005),
                fill=False,
                edgecolor=box_color,
                linewidth=2.2,
                zorder=5,
            )
        )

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


def format_signal_message(pair: str, direction: str, entry_time_str: str, risk_pct: int) -> str:
    arrow = "🟢" if direction == "CALL" else "🔴"
    return (
        "⚡ TRUE FLOW SIGNAL ALERT ⚡\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 Pair: {pair}\n"
        f"{arrow} Direction: {direction}\n"
        "⏱ Expiry: 1 Minute\n"
        f"🕒 Entry Candle: {entry_time_str}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🛡 Risk Management: {risk_pct}% (No Martingale)\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )


def format_result_message(
    pair: str,
    direction: str,
    result_text: str,
    accuracy_pct: float,
) -> str:
    status_icon = "✅" if result_text.startswith("PROFIT") else "❌"
    if direction == "CALL":
        dir_line = "🔼Direction: CALL (Up)"
    else:
        dir_line = "🔽Direction: PUT (Down)"

    return (
        f"{status_icon} TRADE RESULT — {result_text} {status_icon}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 Pair: {pair}\n"
        f"{dir_line}\n"
        "⏳Time Zone: 🇮🇳UTC+5:30\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 Trade Accuracy: {accuracy_pct:.2f}%"
    )


def run_infinite_signals() -> None:
    while True:
        if not BOT_TOKEN or not CHANNEL_ID:
            logger.error("BOT_TOKEN ya CHANNEL_ID missing hai! Secrets check karo.")
            time.sleep(10)
            continue

        tg_send_message("🟢 TRUE FLOW SIGNAL BOT STARTED")

        pair_candles: Dict[str, List[Dict[str, float]]] = {
            p: seed_initial_candles(35, start_price=round(random.uniform(1.05, 5.50), 4))
            for p in PAIRS
        }
        wins = 0
        losses = 0
        pair_index = 0
        last_minute_key: str = ""
        last_result_mono: float = 0.0
        trade_in_progress: bool = False

        while True:
            try:
                if trade_in_progress:
                    time.sleep(1.0)
                    continue

                now_ist = datetime.now(IST_TZ)
                minute_key = now_ist.strftime("%Y-%m-%d %H:%M")
                seconds_to_close = CANDLE_SECONDS - now_ist.second
                since_last_result = time.monotonic() - last_result_mono

                if (
                    seconds_to_close > PRE_ALERT_SECONDS
                    or minute_key == last_minute_key
                    or (last_result_mono > 0 and since_last_result < MIN_GAP_AFTER_RESULT_SEC)
                ):
                    time.sleep(0.5)
                    continue

                # Lock immediately so only ONE signal can be dispatched
                trade_in_progress = True
                last_minute_key = minute_key

                pair = PAIRS[pair_index % len(PAIRS)]
                pair_index += 1

                candles = pair_candles[pair]
                direction = choose_signal_direction(candles)
                risk_pct = random.randint(RISK_MIN, RISK_MAX)

                next_entry_dt = now_ist + timedelta(seconds=seconds_to_close)
                entry_time_str = next_entry_dt.strftime("%H:%M")

                setup_img = render_candle_chart(
                    candles=candles,
                    pair=pair,
                    title_text=f"Signal ({direction}) — Entry {entry_time_str}",
                    out_path=SETUP_CHART_PATH,
                    box_last_candle=False,
                )
                sent_sig = tg_send_photo(
                    setup_img,
                    format_signal_message(pair, direction, entry_time_str, risk_pct),
                )
                logger.info("Signal sent=%s | %s | %s | entry=%s", sent_sig, pair, direction, entry_time_str)

                # Wait for current candle close + next 1-minute traded candle close
                time.sleep(seconds_to_close + CANDLE_SECONDS)

                traded_candle = append_next_traded_candle(candles, direction=direction, wins=wins, losses=losses)
                result_text = evaluate_trade_result(direction=direction, traded_candle=traded_candle)
                is_profit = result_text.startswith("PROFIT")

                if is_profit:
                    wins += 1
                else:
                    losses += 1

                accuracy_pct = (wins / (wins + losses)) * 100.0

                result_img = render_candle_chart(
                    candles=candles,
                    pair=pair,
                    title_text=f"Result: {result_text} ({direction})",
                    out_path=RESULT_CHART_PATH,
                    box_last_candle=True,
                    box_is_profit=is_profit,
                )
                sent_res = tg_send_photo(
                    result_img,
                    format_result_message(pair, direction, result_text, accuracy_pct),
                )
                logger.info(
                    "Result sent=%s | %s | %s | acc=%.2f%%",
                    sent_res,
                    pair,
                    result_text,
                    accuracy_pct,
                )

                last_result_mono = time.monotonic()
                trade_in_progress = False
                time.sleep(1.0)

            except Exception as exc:
                trade_in_progress = False
                logger.exception("Loop error: %s", exc)
                time.sleep(5)


if __name__ == "__main__":
    run_infinite_signals()
