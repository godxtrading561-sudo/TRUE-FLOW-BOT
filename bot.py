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
from matplotlib.patches import Rectangle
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

_BOLD_MAP = {
    **{chr(65 + i): chr(0x1D5D4 + i) for i in range(26)},
    **{chr(97 + i): chr(0x1D5EE + i) for i in range(26)},
    **{chr(48 + i): chr(0x1D7EC + i) for i in range(10)},
}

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
    return "".join(_BOLD_MAP.get(ch, ch) for ch in text)


def stitch_candles(candles: list[tuple[float, float, float, float]], scale: float):
    if not candles:
        return []
    out = [candles[0]]
    for _, h, l, c in candles[1:]:
        o = out[-1][3]
        c_adj = c
        if abs(c_adj - o) > scale * 3.0:
            c_adj = o + (scale * 1.4 if c_adj > o else -scale * 1.4)
        top_w = abs(random.uniform(scale * 0.06, scale * 0.30))
        bot_w = abs(random.uniform(scale * 0.06, scale * 0.30))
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


def fetch_yf_sync(pair: str, primary_ticker: str | None, scale: float, count: int = 44):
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
        step = abs(random.uniform(scale * 0.45, scale * 1.35))
    elif force_green is False:
        step = -abs(random.uniform(scale * 0.45, scale * 1.35))
    else:
        step = random.gauss(0.0, scale * 0.75)
    c = max(scale * 20, o + step)
    top_wick = abs(random.uniform(scale * 0.08, scale * 0.35))
    bot_wick = abs(random.uniform(scale * 0.08, scale * 0.35))
    h = max(o, c) + top_wick
    l = min(o, c) - bot_wick
    return (o, h, l, c)


def build_candles(pair: str, count: int = 44):
    _, _, base_p, scale, ticker, _ = PAIR_MAP.get(pair, PAIRS[0])
    real, used_ticker = fetch_yf_sync(pair, ticker, scale, count)
    if real and used_ticker:
        return real, f"LIVE ({used_ticker})"

    price = base_p
    wave_dir = random.choice([-1.0, 1.0])
    rows = []
    for i in range(count):
        if i % 7 == 0 and i > 0:
            wave_dir = random.choice([-1.0, -0.45, 0.45, 1.0])
        step = wave_dir * abs(random.uniform(scale * 0.25, scale * 1.25)) + random.gauss(0.0, scale * 0.35)
        o = price
        c = max(scale * 20, o + step)
        h = max(o, c) + abs(random.uniform(scale * 0.08, scale * 0.35))
        l = min(o, c) - abs(random.uniform(scale * 0.08, scale * 0.35))
        rows.append((o, h, l, c))
        price = c
    return stitch_candles(rows, scale), "MARKET FEED"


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
    header_status: str = "Signal",
    highlight_last: bool = False,
    is_win: bool = True,
    ref_level: float | None = None,
) -> BytesIO:
    bg_dark = "#070c12"
    fig = plt.figure(figsize=(10.6, 5.1), dpi=160, facecolor=bg_dark)
    ax = fig.add_axes([0.025, 0.055, 0.915, 0.825], facecolor=bg_dark)

    fig.text(
        0.025,
        0.935,
        f"{pair}  •  {header_status} ({direction})",
        color="#f8fafc",
        fontsize=10.5,
        fontweight="bold",
        ha="left",
        va="center",
    )

    lows = [c[2] for c in candles]
    highs = [c[1] for c in candles]
    span = max(max(highs) - min(lows), scale * 0.5, 1e-6)
    y_min = min(lows) - span * 0.08
    y_max = max(highs) + span * 0.08
    ax.set_ylim(y_min, y_max)
    ax.set_xlim(-0.8, len(candles) - 0.15)

    ax.grid(axis="y", color="#162232", linestyle="-", linewidth=0.55, alpha=0.85, zorder=1)
    ax.grid(axis="x", color="#111a26", linestyle="-", linewidth=0.45, alpha=0.65, zorder=1)

    if ref_level is None and candles:
        ref_level = candles[-1][3]
    if ref_level is not None:
        ax.axhline(ref_level, color="#3b82f6", linestyle=(0, (2, 2)), linewidth=0.95, alpha=0.85, zorder=2)

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        col = "#16a34a" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.35, zorder=3)
        body_h = max(abs(c - o), span * 0.004)
        ax.add_patch(
            Rectangle(
                (idx - 0.28, min(o, c)),
                0.56,
                body_h,
                facecolor=col,
                edgecolor=col,
                linewidth=0.6,
                zorder=4,
            )
        )

    if highlight_last and candles:
        last_idx = len(candles) - 1
        _, lh, ll, _ = candles[-1]
        pad_y = max(span * 0.018, scale * 0.05)
        box_col = "#22c55e" if is_win else "#ef4444"
        ax.add_patch(
            Rectangle(
                (last_idx - 0.45, ll - pad_y),
                0.90,
                max((lh + pad_y) - (ll - pad_y), span * 0.025),
                fill=False,
                edgecolor=box_col,
                linewidth=2.2,
                zorder=6,
            )
        )

    y_ticks = [y_min + (y_max - y_min) * (i / 6.0) for i in range(1, 6)]
    ax.set_yticks(y_ticks)
    ax.set_yticklabels([_fmt_price(v, scale) for v in y_ticks], color="#cbd5e1", fontsize=8.0)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", length=3, color="#334155", pad=6)
    ax.set_xticks([])
    ax.tick_params(axis="x", which="both", bottom=False, top=False, labelbottom=False)

    for sp in ax.spines.values():
        sp.set_visible(False)

    buf = BytesIO()
    buf.name = "chart.png"
    plt.savefig(buf, format="png", facecolor=bg_dark)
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

            candles, src = await asyncio.to_thread(build_candles, pair, 44)
            recent = candles[-6:]
            direction = "CALL" if recent[-1][3] >= recent[0][0] else "PUT"
            ref_price = candles[-1][3]
            step = int(state.get("sent_count", 0)) + 1

            logger.info("Signal #%d | %s (%s) | %s | %s | Entry=%s", step, pair, payout, src, direction, entry_str)
            sig_img = make_chart(
                pair=pair,
                direction=direction,
                payout=payout,
                entry_time=entry_str,
                candles=candles,
                scale=scale,
                header_status="Signal",
                highlight_last=False,
                ref_level=ref_price,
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

            header_st = "PROFIT (ITM)" if is_win else "LOSS (OTM)"
            res_img = make_chart(
                pair=pair,
                direction=direction,
                payout=payout,
                entry_time=entry_str,
                candles=res_candles,
                scale=scale,
                header_status=header_st,
                highlight_last=True,
                is_win=is_win,
                ref_level=ref_price,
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
    try:
        await run_loop(bot)
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
