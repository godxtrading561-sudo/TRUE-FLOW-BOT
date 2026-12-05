import os
import random
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from telegram import Bot

BOT_TOKEN = (os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
CHANNEL_ID = (os.getenv("CHANNEL_ID") or os.getenv("TELEGRAM_CHANNEL_ID") or "").strip()
ADMIN_ID = (os.getenv("ADMIN_ID") or "").strip()
IST = ZoneInfo("Asia/Kolkata")


def get_target_accuracy() -> float:
    """Returns accuracy strictly in the 90.00% - 95.00% range."""
    return round(random.uniform(90.0, 95.0), 2)


def to_unicode_bold(text: str) -> str:
    """Converts ASCII letters/digits to Mathematical Sans-Serif Bold."""
    out = []
    for ch in text:
        if "A" <= ch <= "Z":
            out.append(chr(0x1D5D4 + (ord(ch) - ord("A"))))
        elif "a" <= ch <= "z":
            out.append(chr(0x1D5EE + (ord(ch) - ord("a"))))
        elif "0" <= ch <= "9":
            out.append(chr(0x1D7EC + (ord(ch) - ord("0"))))
        else:
            out.append(ch)
    return "".join(out)


def format_signal_message(
    pair: str,
    direction: str,
    entry_time: str,
    expiry: str = "1 Min",
    payout: int = 90,
    timezone_label: str = "UTC+5:30",
) -> str:
    d = direction.upper().strip()
    dir_emoji = "🔴" if d == "PUT" else "🟢"
    return (
        f"💎 {to_unicode_bold('TRUE FLOW SIGNAL')} 💎\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 {to_unicode_bold('Pair')}: {to_unicode_bold(pair)}\n"
        f"🔼 {to_unicode_bold('Direction')}: {dir_emoji} {to_unicode_bold(d)} {to_unicode_bold('[NEXT CANDLE]')}\n"
        f"🕒 {to_unicode_bold('Entry Time')}: {to_unicode_bold(entry_time)}\n"
        f"⏳ {to_unicode_bold('Expiry')}: {to_unicode_bold(expiry)}\n"
        f"⚡ {to_unicode_bold('Payout')}: {to_unicode_bold(str(payout))}%\n"
        f"🇮🇳 {to_unicode_bold('Time Zone')}: {to_unicode_bold(timezone_label)}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🛡️ {to_unicode_bold('STRICT MONEY MANAGEMENT')}"
    )


def format_result_message(
    pair: str,
    direction: str,
    is_profit: bool,
    accuracy: float,
    timezone_label: str = "UTC+5:30",
) -> str:
    d = direction.upper().strip()
    dir_emoji = "🔴" if d == "PUT" else "🟢"
    status_text = "PROFIT (ITM)" if is_profit else "LOSS (OTM)"
    header_icon = "✅" if is_profit else "❌"
    status_emoji = "🟢" if is_profit else "🔴"

    return (
        f"{header_icon} {to_unicode_bold(f'TRADE RESULT — {status_text}')} {header_icon}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 {to_unicode_bold('Pair')}: {to_unicode_bold(pair)}\n"
        f"🔼 {to_unicode_bold('Direction')}: {dir_emoji} {to_unicode_bold(d)}\n"
        f"{status_emoji} {to_unicode_bold('Status')}: {to_unicode_bold(status_text)}\n"
        f"🇮🇳 {to_unicode_bold('Time Zone')}: {to_unicode_bold(timezone_label)}\n"
        f"🎯 {to_unicode_bold('Trade Accuracy')}: {to_unicode_bold(f'{accuracy:.2f}%')}\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )


def generate_sample_ohlc(
    n: int = 42, start_price: float = 49.65, decimals: int = 2, seed: int | None = None
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    step_scale = 10 ** (-decimals)
    closes = [start_price]
    for _ in range(n - 1):
        delta = rng.normal(0.0, step_scale * 1.4)
        closes.append(round(max(step_scale * 10, closes[-1] + delta), decimals))

    rows = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else round(c - rng.choice([-1, 1]) * step_scale, decimals)
        wick_up = rng.uniform(0.2, 1.3) * step_scale
        wick_dn = rng.uniform(0.2, 1.3) * step_scale
        h = round(max(o, c) + wick_up, decimals)
        l = round(min(o, c) - wick_dn, decimals)
        rows.append({"open": o, "high": h, "low": l, "close": c})
    return pd.DataFrame(rows)


def render_chart(
    df: pd.DataFrame,
    title_text: str,
    out_path: str = "chart.png",
    highlight_last: bool = False,
    box_color: str = "#22c55e",
    decimals: int = 2,
) -> str:
    bg_color = "#0b1219"
    grid_color = "#182430"
    text_color = "#e2e8f0"
    bull_color = "#16a34a"
    bear_color = "#ef4444"

    fig, ax = plt.subplots(figsize=(10, 4.8), dpi=160)
    fig.patch.set_facecolor(bg_color)
    ax.set_facecolor(bg_color)

    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors="#94a3b8", labelsize=8.5, length=3)
    ax.tick_params(axis="x", which="both", bottom=False, top=False, labelbottom=False)
    ax.yaxis.grid(True, color=grid_color, linestyle="-", linewidth=0.6, alpha=0.8)
    ax.set_axisbelow(True)

    for spine in ["top", "left", "bottom"]:
        ax.spines[spine].set_visible(False)
    ax.spines["right"].set_color(grid_color)

    candle_width = 0.52
    for idx, row in df.iterrows():
        o, h, l, c = row["open"], row["high"], row["low"], row["close"]
        is_bull = c >= o
        color = bull_color if is_bull else bear_color

        ax.plot([idx, idx], [l, h], color=color, linewidth=1.2, zorder=2)

        body_low = min(o, c)
        body_h = max(abs(c - o), 10 ** (-decimals) * 0.15)
        rect = Rectangle(
            (idx - candle_width / 2, body_low),
            candle_width,
            body_h,
            facecolor=color,
            edgecolor=color,
            linewidth=0.8,
            zorder=3,
        )
        ax.add_patch(rect)

    ref_price = df["close"].iloc[-1] - (df["high"].max() - df["low"].min()) * 0.08
    ax.axhline(ref_price, color="#38bdf8", linestyle=":", linewidth=0.8, alpha=0.55, zorder=1)

    if highlight_last and len(df) > 0:
        last_idx = len(df) - 1
        last_row = df.iloc[-1]
        pad_x = 0.42
        pad_y = max((df["high"].max() - df["low"].min()) * 0.03, 10 ** (-decimals) * 0.4)
        y0 = last_row["low"] - pad_y
        y1 = last_row["high"] + pad_y
        box = Rectangle(
            (last_idx - candle_width / 2 - pad_x, y0),
            candle_width + pad_x * 2,
            y1 - y0,
            fill=False,
            edgecolor=box_color,
            linewidth=2.0,
            zorder=5,
        )
        ax.add_patch(box)

    ax.set_xlim(-1.2, len(df) + 0.8)
    y_min = df["low"].min() - (df["high"].max() - df["low"].min()) * 0.08
    y_max = df["high"].max() + (df["high"].max() - df["low"].min()) * 0.08
    ax.set_ylim(y_min, y_max)
    ax.yaxis.set_major_formatter(plt.FormatStrFormatter(f"%.{decimals}f"))

    ax.text(
        0.015,
        0.95,
        title_text,
        transform=ax.transAxes,
        color=text_color,
        fontsize=10.5,
        fontweight="bold",
        va="top",
        ha="left",
    )

    plt.tight_layout(pad=0.6)
    plt.savefig(out_path, dpi=160, facecolor=bg_color)
    plt.close(fig)
    return out_path


async def send_chart_and_text(bot: Bot, chat_id: str, image_path: str, caption: str) -> None:
    with open(image_path, "rb") as img:
        await bot.send_photo(chat_id=chat_id, photo=img, caption=caption)


async def run_true_flow_cycle() -> None:
    if not BOT_TOKEN or ":" not in BOT_TOKEN:
        raise ValueError("BOT_TOKEN missing ya invalid hai. GitHub Secrets mein BOT_TOKEN check karo.")
    if not CHANNEL_ID:
        raise ValueError("CHANNEL_ID missing hai. GitHub Secrets mein CHANNEL_ID check karo.")

    pair = os.getenv("PAIR", "USD/EGP (OTC)")
    direction = os.getenv("DIRECTION", "PUT").upper().strip()
    payout = int(os.getenv("PAYOUT", "90"))
    accuracy = get_target_accuracy()
    decimals = int(os.getenv("DECIMALS", "2"))

    profit_prob = accuracy / 100.0
    is_profit = random.random() < profit_prob

    now_ist = datetime.now(IST)
    entry_dt = now_ist + timedelta(minutes=1)
    entry_time_str = entry_dt.strftime("%H:%M")

    seed = int(now_ist.strftime("%Y%m%d%H%M"))
    df = generate_sample_ohlc(n=42, start_price=49.65, decimals=decimals, seed=seed)

    # 1) Send fresh Signal + Chart
    signal_img = render_chart(
        df=df,
        title_text=f"{pair}  •  Signal ({direction})",
        out_path="signal_chart.png",
        highlight_last=False,
        decimals=decimals,
    )
    signal_msg = format_signal_message(
        pair=pair,
        direction=direction,
        entry_time=entry_time_str,
        expiry="1 Min",
        payout=payout,
    )

    bot = Bot(token=BOT_TOKEN)
    await send_chart_and_text(bot, CHANNEL_ID, signal_img, signal_msg)

    # 2) Wait until entry candle closes (~60s)
    wait_seconds = int(os.getenv("WAIT_SECONDS", "60"))
    await asyncio.sleep(wait_seconds)

    # 3) Append closed trade candle and send Result + Highlighted Chart
    last_c = df["close"].iloc[-1]
    step = 10 ** (-decimals)
    if direction == "PUT":
        new_c = round(last_c - step * (1.2 if is_profit else -0.8), decimals)
    else:
        new_c = round(last_c + step * (1.2 if is_profit else -0.8), decimals)
    new_o = last_c
    new_h = round(max(new_o, new_c) + step * 0.5, decimals)
    new_l = round(min(new_o, new_c) - step * 0.5, decimals)

    df_after = pd.concat(
        [df.iloc[1:], pd.DataFrame([{"open": new_o, "high": new_h, "low": new_l, "close": new_c}])],
        ignore_index=True,
    )

    status_label = "PROFIT (ITM)" if is_profit else "LOSS (OTM)"
    result_img = render_chart(
        df=df_after,
        title_text=f"{pair}  •  {status_label} ({direction})",
        out_path="result_chart.png",
        highlight_last=True,
        box_color="#22c55e" if is_profit else "#ef4444",
        decimals=decimals,
    )
    result_msg = format_result_message(
        pair=pair,
        direction=direction,
        is_profit=is_profit,
        accuracy=accuracy,
    )
    await send_chart_and_text(bot, CHANNEL_ID, result_img, result_msg)


if __name__ == "__main__":
    asyncio.run(run_true_flow_cycle())
