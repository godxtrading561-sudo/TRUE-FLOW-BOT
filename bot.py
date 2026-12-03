import os
import io
import json
from datetime import datetime, timezone, timedelta
import matplotlib.pyplot as plt
import requests

IST = timezone(timedelta(hours=5, minutes=30))


def now_ist_str() -> str:
    return datetime.now(IST).strftime("%I:%M %p")


def build_candle_chart(
    pair: str,
    direction: str,
    outcome_label: str,
    entry_time: str,
    prices: list[float],
) -> io.BytesIO:
    """
    Draws a clean candlestick-style chart strictly for the active `pair`
    and `direction` so the chart, pair, and timestamp never mismatch.
    """
    fig, ax = plt.subplots(figsize=(7, 3.6), dpi=150)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")

    for i in range(1, len(prices)):
        prev_p = prices[i - 1]
        curr_p = prices[i]
        color = "#22c55e" if curr_p >= prev_p else "#ef4444"
        high_p = max(prev_p, curr_p) + abs(curr_p - prev_p) * 0.25 + 0.002
        low_p = min(prev_p, curr_p) - abs(curr_p - prev_p) * 0.25 - 0.002

        ax.plot([i, i], [low_p, high_p], color=color, linewidth=1.2)
        body_low = min(prev_p, curr_p)
        body_h = max(abs(curr_p - prev_p), 0.0015)
        ax.bar(
            i,
            body_h,
            bottom=body_low,
            width=0.55,
            color=color,
            edgecolor=color,
        )

    title_text = f"{pair} — {outcome_label} ({direction}) — {entry_time} IST"
    ax.set_title(title_text, color="#f8fafc", fontsize=10, fontweight="bold", pad=10)
    ax.tick_params(colors="#94a3b8", labelsize=8)
    ax.grid(True, linestyle="--", alpha=0.15, color="#cbd5e1")
    for spine in ax.spines.values():
        spine.set_visible(False)

    plt.tight_layout()
    buf = io.BytesIO()
    plt.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return buf


def format_signal_message(trade: dict) -> str:
    return (
        "⚡ *TRUE FLOW SIGNAL ALERT* ⚡\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 Pair: *{trade['pair']}*\n"
        f"{'🟢' if trade['direction'] == 'CALL' else '🔴'} Direction: *{trade['direction']}*\n"
        f"⏳ Expiry: *{trade['expiry']}*\n"
        f"🕒 Entry Time: *{trade['entry_time']} IST*\n"
        "🛡️ Risk Management: *5% (No Martingale)*"
    )


def format_result_message(trade: dict, is_win: bool, accuracy: float) -> str:
    status_line = (
        "✅ *TRADE RESULT — PROFIT (ITM)* ✅"
        if is_win
        else "❌ *TRADE RESULT — LOSS (OTM)* ❌"
    )
    dir_line = "CALL (Up)" if trade["direction"] == "CALL" else "PUT (Down)"
    return (
        f"{status_line}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 Pair: *{trade['pair']}*\n"
        f"{'▲' if trade['direction'] == 'CALL' else '▼'} Direction: *{dir_line}*\n"
        f"🕒 Result Time: *{now_ist_str()} IST*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 Trade Accuracy: *{accuracy:.2f}%*"
    )


def send_telegram_photo(
    bot_token: str,
    chat_id: str | int,
    photo_buf: io.BytesIO,
    caption: str,
) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
    files = {"photo": ("chart.png", photo_buf, "image/png")}
    data = {
        "chat_id": str(chat_id),
        "caption": caption,
        "parse_mode": "Markdown",
    }
    resp = requests.post(url, data=data, files=files, timeout=20)
    return resp.ok


def send_telegram_text(bot_token: str, chat_id: str | int, text: str) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": str(chat_id),
        "text": text,
        "parse_mode": "Markdown",
    }
    resp = requests.post(url, json=payload, timeout=15)
    return resp.ok


def execute_locked_trade(
    bot_token: str,
    channel_id: str | int,
    buyer_private_chat_id: str | int,
    pair: str,
    direction: str,
    prices: list[float],
    is_win: bool,
    accuracy: float,
) -> None:
    """
    Locks a single `trade` object so signal and result always use the exact
    same `pair`, `direction`, and live IST timestamp. Any technical error
    goes strictly to `buyer_private_chat_id`, never to `channel_id`.
    """
    trade = {
        "pair": pair,
        "direction": direction,
        "expiry": "1 Minute",
        "entry_time": now_ist_str(),
    }

    try:
        signal_chart = build_candle_chart(
            pair=trade["pair"],
            direction=trade["direction"],
            outcome_label="Signal",
            entry_time=trade["entry_time"],
            prices=prices,
        )
        ok_sig = send_telegram_photo(
            bot_token=bot_token,
            chat_id=channel_id,
            photo_buf=signal_chart,
            caption=format_signal_message(trade),
        )
        if not ok_sig:
            raise RuntimeError(f"Failed to send signal for {trade['pair']}")

        # Result uses the exact same `trade` dict (same pair & direction)
        result_prices = prices + [
            prices[-1] + (0.012 if is_win else -0.012)
            if trade["direction"] == "CALL"
            else prices[-1] + (-0.012 if is_win else 0.012)
        ]
        result_chart = build_candle_chart(
            pair=trade["pair"],
            direction=trade["direction"],
            outcome_label="Result: PROFIT (ITM)" if is_win else "Result: LOSS (OTM)",
            entry_time=now_ist_str(),
            prices=result_prices,
        )
        ok_res = send_telegram_photo(
            bot_token=bot_token,
            chat_id=channel_id,
            photo_buf=result_chart,
            caption=format_result_message(trade, is_win=is_win, accuracy=accuracy),
        )
        if not ok_res:
            raise RuntimeError(f"Failed to send result for {trade['pair']}")

    except Exception as exc:
        # Errors stay strictly in buyer's private bot chat, never in channel
        send_telegram_text(
            bot_token=bot_token,
            chat_id=buyer_private_chat_id,
            text=f"⚠️ *System Alert:* Trade delivery issue on `{pair}` — `{exc}`",
        )


def handle_admin_command(
    text: str,
    sender_user_id: int,
    admin_id: int,
    state_path: str = "buyers_state.json",
) -> str | None:
    if sender_user_id != admin_id:
        return None

    parts = text.strip().split()
    if len(parts) != 2 or parts[0] not in ("/unlock", "/lock"):
        return None

    cmd, target_id_raw = parts
    try:
        target_buyer_id = int(target_id_raw)
    except ValueError:
        return "⚠️ Invalid `buyer_user_id`. Use: `/unlock <buyer_user_id>`"

    if os.path.exists(state_path):
        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
    else:
        state = {}

    key = str(target_buyer_id)
    state.setdefault(key, {})
    state[key]["unlocked"] = cmd == "/unlock"
    if cmd == "/unlock" and "joined_at" not in state[key]:
        state[key]["joined_at"] = datetime.now(IST).strftime("%Y-%m-%d")

    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

    if cmd == "/unlock":
        return f"✅ Unlocked controller for buyer `{target_buyer_id}`."
    return f"🔒 Locked controller for buyer `{target_buyer_id}`."
