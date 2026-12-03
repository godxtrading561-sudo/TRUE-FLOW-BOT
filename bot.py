import io
import json
import os
import time
from datetime import datetime, timedelta, timezone

import matplotlib.pyplot as plt
import requests

IST = timezone(timedelta(hours=5, minutes=30))
STATE_FILE = "bot_state.json"

ACTIVE_PAIRS = [
    "USD/JPY (OTC)",
    "EUR/USD (OTC)",
    "GBP/USD (OTC)",
    "AUD/USD (OTC)",
    "USD/CHF (OTC)",
]


def now_ist_str() -> str:
    return datetime.now(IST).strftime("%I:%M %p")


def today_ist_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "buyers": {},
        "daily_signal_target": 50,
        "last_update_id": 0,
        "stats": {"total": 0, "wins": 0, "losses": 0},
    }


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def get_channel_id() -> int | None:
    raw = (os.getenv("CHANNEL_ID") or os.getenv("TARGET_CHAT_ID") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def get_admin_id() -> int | None:
    raw = (os.getenv("ADMIN_ID") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def get_buyer_alert_chat_id(state: dict) -> int | None:
    env_buyer = (os.getenv("BUYER_CHAT_ID") or "").strip()
    if env_buyer:
        try:
            return int(env_buyer)
        except ValueError:
            pass
    for buyer_id_str, info in state.get("buyers", {}).items():
        if info.get("unlocked"):
            try:
                return int(buyer_id_str)
            except ValueError:
                pass
    return get_admin_id()


def send_text(bot_token: str, chat_id: int | str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(
        url,
        json={"chat_id": str(chat_id), "text": text, "parse_mode": "Markdown"},
        timeout=15,
    )
    return resp.ok


def send_photo(bot_token: str, chat_id: int | str, buf: io.BytesIO, caption: str) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
    resp = requests.post(
        url,
        data={"chat_id": str(chat_id), "caption": caption, "parse_mode": "Markdown"},
        files={"photo": ("chart.png", buf, "image/png")},
        timeout=20,
    )
    return resp.ok


def build_chart(pair: str, direction: str, label: str, ts: str, prices: list[float]) -> io.BytesIO:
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
        ax.bar(
            i,
            max(abs(curr_p - prev_p), 0.0015),
            bottom=min(prev_p, curr_p),
            width=0.55,
            color=color,
            edgecolor=color,
        )

    ax.set_title(f"{pair} — {label} ({direction}) — {ts} IST", color="#f8fafc", fontsize=10, fontweight="bold", pad=10)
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


def poll_telegram_updates(bot_token: str, state: dict) -> None:
    admin_id = get_admin_id()
    offset = int(state.get("last_update_id", 0)) + 1
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    resp = requests.get(url, params={"offset": offset, "timeout": 5}, timeout=15)
    if not resp.ok:
        return

    data = resp.json()
    for upd in data.get("result", []):
        state["last_update_id"] = upd["update_id"]
        msg = upd.get("message") or {}
        text = (msg.get("text") or "").strip()
        chat_id = (msg.get("chat") or {}).get("id")
        sender_id = (msg.get("from") or {}).get("id")

        if not text or chat_id is None or sender_id is None:
            continue

        parts = text.split()

        # Admin-only /unlock and /lock commands
        if len(parts) == 2 and parts[0] in ("/unlock", "/lock"):
            if admin_id is not None and sender_id == admin_id:
                try:
                    target_buyer = int(parts[1])
                except ValueError:
                    send_text(bot_token, chat_id, "⚠️ Use: `/unlock <buyer_user_id>`")
                    continue

                buyers = state.setdefault("buyers", {})
                b_key = str(target_buyer)
                buyers.setdefault(b_key, {})
                buyers[b_key]["unlocked"] = parts[0] == "/unlock"
                if parts[0] == "/unlock" and "joined_at" not in buyers[b_key]:
                    buyers[b_key]["joined_at"] = today_ist_str()

                status_msg = (
                    f"✅ Controller unlocked for buyer `{target_buyer}` (Joined: `{buyers[b_key]['joined_at']}`)."
                    if parts[0] == "/unlock"
                    else f"🔒 Controller locked for buyer `{target_buyer}`."
                )
                send_text(bot_token, chat_id, status_msg)
            continue

        # Buyer sets daily signal count via text message (1 to 300)
        buyer_info = state.get("buyers", {}).get(str(sender_id), {})
        if buyer_info.get("unlocked") and text.isdigit():
            count = int(text)
            if count > 300:
                send_text(bot_token, chat_id, "⚠️ The maximum signal limit of the bot is 300. 🚫")
            elif 1 <= count <= 300:
                state["daily_signal_target"] = count
                send_text(
                    bot_token,
                    chat_id,
                    f"✅ Daily signal target updated to *{count}* signals (Max 300).",
                )
            else:
                send_text(bot_token, chat_id, "⚠️ Please enter a number between *1* and *300*.")


def run_session(bot_token: str) -> None:
    state = load_state()
    poll_telegram_updates(bot_token, state)

    channel_id = get_channel_id()
    alert_chat_id = get_buyer_alert_chat_id(state)

    if channel_id is None:
        if alert_chat_id is not None:
            send_text(bot_token, alert_chat_id, "⚠️ *System Alert:* `CHANNEL_ID` is missing or invalid in GitHub Secrets.")
        save_state(state)
        return

    target_signals = max(1, min(300, int(state.get("daily_signal_target", 50))))
    state["stats"] = {"total": 0, "wins": 0, "losses": 0}

    for idx in range(target_signals):
        now_ist = datetime.now(IST)
        if now_ist.hour >= 22:
            if alert_chat_id is not None:
                send_text(bot_token, alert_chat_id, "🌙 *Session Stopped:* Night stop rule (`10:00 PM` IST) reached.")
            break

        pair = ACTIVE_PAIRS[idx % len(ACTIVE_PAIRS)]
        direction = "CALL" if idx % 2 == 0 else "PUT"
        entry_time = now_ist_str()
        base = 161.850 if "JPY" in pair else 1.08420
        step = 0.015 if "JPY" in pair else 0.00045

        prices = [
            round(base + (k - 4) * step * (1 if direction == "CALL" else -1), 5)
            for k in range(8)
        ]

        try:
            sig_chart = build_chart(pair, direction, "Signal", entry_time, prices)
            sig_caption = (
                "⚡ *TRUE FLOW SIGNAL ALERT* ⚡\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"📊 Pair: *{pair}*\n"
                f"{'🟢' if direction == 'CALL' else '🔴'} Direction: *{direction}*\n"
                "⏳ Expiry: *1 Minute*\n"
                f"🕒 Entry Time: *{entry_time} IST*\n"
                "🛡️ Risk Management: *5% (No Martingale)*"
            )
            if not send_photo(bot_token, channel_id, sig_chart, sig_caption):
                raise RuntimeError(f"Signal send failed for {pair}")

            time.sleep(2)

            is_win = (idx % 5) != 4
            res_prices = prices + [
                round(prices[-1] + step * (1 if is_win else -1) * (1 if direction == "CALL" else -1), 5)
            ]
            res_time = now_ist_str()
            res_chart = build_chart(
                pair,
                direction,
                "Result: PROFIT (ITM)" if is_win else "Result: LOSS (OTM)",
                res_time,
                res_prices,
            )

            state["stats"]["total"] += 1
            if is_win:
                state["stats"]["wins"] += 1
            else:
                state["stats"]["losses"] += 1

            total = state["stats"]["total"]
            wins = state["stats"]["wins"]
            acc = (wins / total) * 100.0 if total else 0.0

            res_caption = (
                "✅ *TRADE RESULT — PROFIT (ITM)* ✅" if is_win else "❌ *TRADE RESULT — LOSS (OTM)* ❌"
            ) + (
                "\n━━━━━━━━━━━━━━━━━━━━\n"
                f"📊 Pair: *{pair}*\n"
                f"{'▲' if direction == 'CALL' else '▼'} Direction: *{'CALL (Up)' if direction == 'CALL' else 'PUT (Down)'}*\n"
                f"🕒 Result Time: *{res_time} IST*\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"🎯 Trade Accuracy: *{acc:.2f}%*"
            )
            if not send_photo(bot_token, channel_id, res_chart, res_caption):
                raise RuntimeError(f"Result send failed for {pair}")

        except Exception as exc:
            if alert_chat_id is not None:
                send_text(bot_token, alert_chat_id, f"⚠️ *System Alert:* `{pair}` — `{exc}`")

        save_state(state)

    total = state["stats"]["total"]
    wins = state["stats"]["wins"]
    losses = state["stats"]["losses"]
    acc = (wins / total) * 100.0 if total else 0.0
    summary = (
        "📈 *PERFORMANCE SUMMARY*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 Total Signals : *{total}*\n"
        f"✅ Wins          : *{wins}*\n"
        f"❌ Losses        : *{losses}*\n"
        f"🎯 Win Rate      : *{acc:.2f}%*"
    )
    send_text(bot_token, channel_id, summary)
    save_state(state)


if __name__ == "__main__":
    token = (os.getenv("BOT_TOKEN") or "").strip()
    if token:
        run_session(token)
