import io
import json
import os
import time
from datetime import datetime, timedelta, timezone

import matplotlib.pyplot as plt
import pandas as pd
import requests
import yfinance as yf

IST = timezone(timedelta(hours=5, minutes=30))
STATE_FILE = "bot_state.json"

PAIR_SYMBOLS = {
    "AUD/CAD": "AUDCAD=X",
    "USD/JPY": "USDJPY=X",
    "EUR/USD": "EURUSD=X",
    "GBP/USD": "GBPUSD=X",
    "AUD/USD": "AUDUSD=X",
    "USD/CHF": "USDCHF=X",
}

ACTIVE_PAIRS = list(PAIR_SYMBOLS.keys())


def now_ist_str() -> str:
    return datetime.now(IST).strftime("%H:%M")


def today_ist_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("buyers", {})
            data.setdefault("daily_signal_target", 50)
            data.setdefault("last_update_id", 0)
            data.setdefault("stats", {"total": 0, "wins": 0, "losses": 0})
            data.setdefault("last_error_key", "")
            return data
    return {
        "buyers": {},
        "daily_signal_target": 50,
        "last_update_id": 0,
        "stats": {"total": 0, "wins": 0, "losses": 0},
        "last_error_key": "",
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


def notify_alert_once(bot_token: str, chat_id: int | None, state: dict, key: str, message: str) -> None:
    if chat_id is None or state.get("last_error_key") == key:
        return
    state["last_error_key"] = key
    send_text(bot_token, chat_id, message)


def send_text(bot_token: str, chat_id: int | str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for attempt in range(3):
        resp = requests.post(
            url,
            json={"chat_id": str(chat_id), "text": text, "parse_mode": "Markdown"},
            timeout=15,
        )
        if resp.ok:
            return True
        if resp.status_code == 429:
            retry_after = int(resp.json().get("parameters", {}).get("retry_after", 5))
            time.sleep(min(retry_after + 1, 20))
            continue
        time.sleep(2 * (attempt + 1))
    return False


def send_photo(bot_token: str, chat_id: int | str, buf: io.BytesIO, caption: str) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
    for attempt in range(3):
        buf.seek(0)
        resp = requests.post(
            url,
            data={"chat_id": str(chat_id), "caption": caption, "parse_mode": "Markdown"},
            files={"photo": ("chart.png", buf, "image/png")},
            timeout=25,
        )
        if resp.ok:
            return True
        if resp.status_code == 429:
            retry_after = int(resp.json().get("parameters", {}).get("retry_after", 6))
            time.sleep(min(retry_after + 1, 25))
            continue
        time.sleep(2 * (attempt + 1))
    return False


def fetch_real_candles(pair: str, num_candles: int = 28) -> list[tuple[float, float, float, float]]:
    yf_symbol = PAIR_SYMBOLS.get(pair, "EURUSD=X")
    df = yf.download(tickers=yf_symbol, period="1d", interval="1m", progress=False)
    if df is None or len(df) < 10:
        df = yf.download(tickers=yf_symbol, period="5d", interval="5m", progress=False)

    if df is None or df.empty:
        raise RuntimeError(f"No real market candles returned for {pair}")

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(num_candles)
    if len(df) < 4:
        raise RuntimeError(f"Insufficient real candle bars for {pair}")

    candles: list[tuple[float, float, float, float]] = []
    for _, row in df.iterrows():
        o = float(row["Open"])
        c = float(row["Close"])
        h = float(row["High"])
        l = float(row["Low"])
        # Ensure high/low always wrap open/close cleanly
        h = max(h, o, c)
        l = min(l, o, c)
        candles.append((o, c, h, l))
    return candles


def pick_setup_direction(candles: list[tuple[float, float, float, float]]) -> str | None:
    """
    Looks for short-term candle momentum across the last 3 closed candles
    before picking CALL or PUT. Returns None if market is flat/indecisive.
    """
    last_three = candles[-3:]
    bull_count = sum(1 for o, c, _, _ in last_three if c > o)
    bear_count = sum(1 for o, c, _, _ in last_three if c < o)

    if bull_count >= 2 and last_three[-1][1] >= last_three[0][0]:
        return "CALL"
    if bear_count >= 2 and last_three[-1][1] <= last_three[0][0]:
        return "PUT"
    return None


def build_chart(
    pair: str,
    direction: str,
    label: str,
    ts: str,
    candles: list[tuple[float, float, float, float]],
) -> io.BytesIO:
    fig, ax = plt.subplots(figsize=(8.6, 4.4), dpi=160)
    fig.patch.set_facecolor("#121826")
    ax.set_facecolor("#121826")

    all_highs = [c[2] for c in candles]
    all_lows = [c[3] for c in candles]
    price_span = max(max(all_highs) - min(all_lows), 1e-6)
    min_body = price_span * 0.035

    for idx, (open_p, close_p, high_p, low_p) in enumerate(candles):
        is_bull = close_p >= open_p
        color = "#22c55e" if is_bull else "#ef4444"

        ax.vlines(idx, low_p, high_p, color=color, linewidth=1.35, zorder=2)

        raw_body = abs(close_p - open_p)
        body_height = max(raw_body, min_body)
        if raw_body < min_body:
            mid = (open_p + close_p) / 2.0
            body_bottom = mid - body_height / 2.0
        else:
            body_bottom = min(open_p, close_p)

        ax.bar(
            idx,
            body_height,
            bottom=body_bottom,
            width=0.60,
            color=color,
            edgecolor=color,
            linewidth=0.7,
            zorder=3,
        )

    ax.set_title(
        f"{pair} — {label} ({direction}) — Entry {ts}",
        color="#f8fafc",
        fontsize=11,
        fontweight="bold",
        pad=12,
    )
    step_x = max(1, len(candles) // 6)
    ax.set_xticks(range(0, len(candles), step_x))
    ax.ticklabel_format(style="plain", axis="y", useOffset=False)
    ax.tick_params(axis="both", colors="#cbd5e1", labelsize=8.5)
    ax.grid(True, which="major", linestyle="-", linewidth=0.5, alpha=0.14, color="#94a3b8")
    ax.set_axisbelow(True)

    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color("#334155")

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
        notify_alert_once(
            bot_token,
            alert_chat_id,
            state,
            "missing_channel_id",
            "⚠️ *System Alert:* `CHANNEL_ID` is missing or invalid in GitHub Secrets.",
        )
        save_state(state)
        return

    target_signals = max(1, min(300, int(state.get("daily_signal_target", 50))))
    state["stats"] = {"total": 0, "wins": 0, "losses": 0}

    signals_sent = 0
    attempts = 0
    max_attempts = target_signals * 3

    while signals_sent < target_signals and attempts < max_attempts:
        attempts += 1
        now_ist = datetime.now(IST)
        if now_ist.hour >= 22:
            notify_alert_once(
                bot_token,
                alert_chat_id,
                state,
                f"night_stop_{today_ist_str()}",
                "🌙 *Session Stopped:* Night stop rule (`10:00 PM` IST) reached.",
            )
            break

        pair = ACTIVE_PAIRS[attempts % len(ACTIVE_PAIRS)]

        try:
            candles = fetch_real_candles(pair, num_candles=28)
            direction = pick_setup_direction(candles)
            if direction is None:
                time.sleep(5)
                continue

            entry_price = candles[-1][1]
            entry_time = now_ist_str()

            sig_chart = build_chart(pair, direction, "Signal", entry_time, candles)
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

            time.sleep(60)

            res_candles = fetch_real_candles(pair, num_candles=28)
            exit_price = res_candles[-1][1]
            is_win = (exit_price > entry_price) if direction == "CALL" else (exit_price < entry_price)
            res_time = now_ist_str()

            res_chart = build_chart(
                pair,
                direction,
                "Result: PROFIT (ITM)" if is_win else "Result: LOSS (OTM)",
                res_time,
                res_candles,
            )

            signals_sent += 1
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

            state["last_error_key"] = ""
            time.sleep(8)

        except Exception as exc:
            notify_alert_once(
                bot_token,
                alert_chat_id,
                state,
                f"err_{pair}_{str(exc)[:60]}",
                f"⚠️ *System Alert:* `{pair}` — `{exc}`",
            )
            time.sleep(5)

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
