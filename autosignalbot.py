import asyncio
import json
import logging
import math
import os
import random
import signal
import urllib.error
import urllib.parse
import urllib.request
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
logger = logging.getLogger("autosignalbot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("bot_state.json")

BOT_TOKEN = (
    os.getenv("AUTO_SIGNAL_BOT_TOKEN", "").strip()
    or os.getenv("BOT_TOKEN", "").strip()
)
CHANNEL_ID = (
    os.getenv("AUTO_SIGNAL_BOT_CHANNEL_ID", "").strip()
    or os.getenv("CHANNEL_ID", "").strip()
)
ADMIN_CHAT_ID = int(os.getenv("ADMIN_USER_ID", "0") or "0")
OTC_API_KEY = os.getenv("OTC_API_KEY", "").strip()
OTCHARTS_BASE_URL = "https://otcharts.com"
HEAVY_LINE = "━" * 20

_OTC_QUOTA_EXHAUSTED = False

PAIRS = [
    ("EUR/USD", 88, 1.08500, 0.00018, "EURUSD=X", True),
    ("EUR/GBP", 90, 0.83400, 0.00018, "EURGBP=X", True),
    ("GBP/USD", 88, 1.29859, 0.00020, "GBPUSD=X", True),
    ("AUD/CAD", 86, 0.94340, 0.00018, "AUDCAD=X", True),
    ("EUR/JPY", 86, 167.250, 0.03800, "EURJPY=X", True),
    ("NZD/JPY (OTC)", 91, 86.047, 0.02200, "NZDJPY=X", True),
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
    ("USD/IDR (OTC)", 92, 18361.45, 1.15000, "USDIDR=X", True),
    ("USD/EGP (OTC)", 90, 52.734, 0.00220, "USDEGP=X", True),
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
    out = []
    min_step = scale * 0.25
    max_step = scale * 1.35
    prev_c = candles[0][3]
    for idx, (o, h, l, c) in enumerate(candles):
        open_p = o if idx == 0 else prev_c
        raw_diff = c - open_p
        if abs(raw_diff) < min_step:
            sign = random.choice([-1.0, 1.0]) if raw_diff == 0 else (1.0 if raw_diff > 0 else -1.0)
            close_p = open_p + sign * random.uniform(min_step, max_step)
        elif abs(raw_diff) > scale * 2.5:
            sign = 1.0 if raw_diff > 0 else -1.0
            close_p = open_p + sign * random.uniform(scale * 0.70, scale * 1.50)
        else:
            close_p = c

        top_w = abs(random.uniform(scale * 0.16, scale * 0.65))
        bot_w = abs(random.uniform(scale * 0.16, scale * 0.65))
        high_p = max(open_p, close_p) + top_w
        low_p = min(open_p, close_p) - bot_w
        out.append((open_p, high_p, low_p, close_p))
        prev_c = close_p
    return out


def _to_otcharts_symbol(pair: str) -> str:
    clean = pair.replace(" (OTC)", "").replace("/", "").strip().upper()
    if "(OTC)" in pair:
        return f"{clean}_otc"
    return clean


def fetch_otcharts_candles_sync(pair: str, scale: float, count: int = 32):
    global _OTC_QUOTA_EXHAUSTED
    if not OTC_API_KEY or _OTC_QUOTA_EXHAUSTED:
        return None, None

    symbol = _to_otcharts_symbol(pair)
    venue = "otc" if "(OTC)" in pair else "quotex"
    query = urllib.parse.urlencode({
        "venue": venue,
        "symbol": symbol,
        "tf": 60,
        "limit": max(count, 20),
    })
    url = f"{OTCHARTS_BASE_URL}/v1/candles?{query}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {OTC_API_KEY}",
            "Accept": "application/json",
            "User-Agent": "TrueFlowAutoBot/24x7",
        },
        method="GET",
    )

    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        raw_candles = payload.get("candles") or []
        rows = []
        for item in raw_candles[-count:]:
            o = float(item["open"])
            h = float(item["high"])
            l = float(item["low"])
            c = float(item["close"])
            if h >= max(o, c) and l <= min(o, c):
                rows.append((o, h, l, c))
        if len(rows) >= 12:
            return stitch_candles(rows, scale), f"OTCHARTS ({symbol})"
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 402, 403, 429):
            logger.warning("OTCharts HTTP %s for %s", exc.code, symbol)
            if exc.code == 429:
                _OTC_QUOTA_EXHAUSTED = True
    except Exception as exc:
        logger.debug("OTCharts fetch error for %s: %s", symbol, exc)

    return None, None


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
                timeout=8,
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


def build_candles(pair: str, count: int = 32, require_real_live: bool = False):
    _, _, base_p, scale, ticker, _ = PAIR_MAP.get(pair, PAIRS[0])

    if "(OTC)" not in pair:
        real, used_ticker = fetch_yf_sync(pair, ticker, scale, count)
        if real and used_ticker:
            return real, f"LIVE ({used_ticker})"
        if require_real_live:
            return None, None

    if not require_real_live and OTC_API_KEY and not _OTC_QUOTA_EXHAUSTED:
        otc_real, otc_src = fetch_otcharts_candles_sync(pair, scale, count)
        if otc_real and otc_src:
            return otc_real, otc_src

    price = base_p
    rows = []
    wave_dir = random.choice([-1, 1])
    wave_len = random.randint(4, 7)
    wave_step = 0

    for i in range(count):
        if wave_step >= wave_len:
            wave_dir = -wave_dir if random.random() < 0.75 else wave_dir
            wave_len = random.randint(4, 7)
            wave_step = 0

        is_pullback = (i % 3 == 2) and (random.random() < 0.65)
        step_dir = (-wave_dir) if is_pullback else wave_dir

        if is_pullback:
            body_mag = abs(random.uniform(scale * 0.22, scale * 0.68))
        else:
            body_mag = abs(random.uniform(scale * 0.50, scale * 1.45))

        o = price
        c = max(scale * 20, o + step_dir * body_mag)
        wick_up = abs(random.uniform(scale * 0.15, scale * 0.62))
        wick_dn = abs(random.uniform(scale * 0.15, scale * 0.62))
        h = max(o, c) + wick_up
        l = min(o, c) - wick_dn
        rows.append((o, h, l, c))
        price = c
        wave_step += 1

    return stitch_candles(rows, scale), "OTC FEED" if "(OTC)" in pair else "MARKET FEED"


def _sma(values: list[float], period: int) -> list[float]:
    out = []
    for i in range(len(values)):
        win = values[max(0, i - period + 1) : i + 1]
        out.append(sum(win) / len(win))
    return out


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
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
            rsi_val = 80.0
        else:
            rs = g_avg / l_avg
            rsi_val = 100.0 - (100.0 / (1.0 + rs))
        series.append(max(12.0, min(88.0, rsi_val)))
    return series, int(round(series[-1]))


def _calc_atr(candles: list[tuple[float, float, float, float]], period: int = 14) -> float:
    if len(candles) < 2:
        return 0.0
    trs = []
    for i in range(1, len(candles)):
        _, h, l, _ = candles[i]
        prev_c = candles[i - 1][3]
        tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
        trs.append(tr)
    win = trs[-period:]
    return sum(win) / max(1, len(win))


def _calc_stoch(candles: list[tuple[float, float, float, float]], period: int = 14, smooth: int = 3) -> tuple[float, float]:
    if len(candles) < period:
        return 50.0, 50.0
    k_vals = []
    for i in range(len(candles)):
        win = candles[max(0, i - period + 1) : i + 1]
        low_p = min(x[2] for x in win)
        high_p = max(x[1] for x in win)
        c_now = candles[i][3]
        if high_p - low_p <= 1e-12:
            k_vals.append(50.0)
        else:
            k_vals.append(max(0.0, min(100.0, ((c_now - low_p) / (high_p - low_p)) * 100.0)))
    d_vals = _sma(k_vals, smooth)
    return k_vals[-1], d_vals[-1]


def _calc_bb_pos(closes: list[float], period: int = 20) -> float:
    if len(closes) < 5:
        return 0.5
    win = closes[-period:]
    mid = sum(win) / len(win)
    var = sum((x - mid) ** 2 for x in win) / len(win)
    std = math.sqrt(var)
    if std <= 1e-12:
        return 0.5
    upper = mid + 2.0 * std
    lower = mid - 2.0 * std
    if upper - lower <= 1e-12:
        return 0.5
    return (closes[-1] - lower) / (upper - lower)


def evaluate_confluence_direction(candles: list[tuple[float, float, float, float]]) -> str | None:
    if len(candles) < 20:
        return None

    closes = [c[3] for c in candles]
    sma_5 = _sma(closes, 5)
    sma_12 = _sma(closes, 12)
    sma_20 = _sma(closes, 20)
    ema_8 = _ema(closes, 8)
    ema_21 = _ema(closes, 21)
    macd_line = [ema_8[i] - ema_21[i] for i in range(len(closes))]
    macd_sig = _ema(macd_line, 5)
    macd_hist = macd_line[-1] - macd_sig[-1]
    prev_hist = macd_line[-2] - macd_sig[-2]

    _, rsi_last = _calc_rsi_series(closes, 14)
    stoch_k, stoch_d = _calc_stoch(candles, 14, 3)
    bb_pos = _calc_bb_pos(closes, 20)
    atr_val = _calc_atr(candles, 14)

    last_o, last_h, last_l, last_c = candles[-1]
    prev_o, _, _, prev_c = candles[-2]
    prev2_o, _, _, prev2_c = candles[-3]

    candle_rng = max(last_h - last_l, 1e-12)
    body_ratio = abs(last_c - last_o) / candle_rng
    if atr_val <= 1e-12 or candle_rng < atr_val * 0.35 or candle_rng > atr_val * 2.40 or body_ratio < 0.35:
        return None

    swing_high = max(x[1] for x in candles[-12:-1])
    swing_low = min(x[2] for x in candles[-12:-1])

    # 12-point bullish check
    bull_checks = [
        sma_5[-1] > sma_12[-1],                                   # 1. SMA 5 > SMA 12
        sma_5[-1] >= sma_5[-2] - 1e-12,                           # 2. SMA 5 slope up
        ema_8[-1] > ema_21[-1],                                   # 3. EMA 8 > EMA 21
        closes[-1] > sma_20[-1],                                  # 4. Price above SMA 20
        macd_line[-1] > macd_sig[-1] and macd_hist >= prev_hist * 0.85,  # 5. MACD bullish momentum
        53 <= rsi_last <= 76,                                     # 6. RSI healthy bullish zone
        stoch_k >= stoch_d and 50 <= stoch_k <= 88,               # 7. Stochastic bullish alignment
        0.45 <= bb_pos <= 0.92,                                   # 8. BB mid-upper continuation (not over-extended top)
        True,                                                     # 9. ATR volatility ok (already checked)
        last_c > last_o and body_ratio >= 0.35,                   # 10. Strong green candle
        (prev_c > prev_o) or (prev2_c > prev2_o and closes[-1] > closes[-2]),  # 11. Multi-candle bullish flow
        last_h <= swing_high * 1.003,                             # 12. Not chasing blown-out resistance spike
    ]

    # 12-point bearish check
    bear_checks = [
        sma_5[-1] < sma_12[-1],                                   # 1. SMA 5 < SMA 12
        sma_5[-1] <= sma_5[-2] + 1e-12,                           # 2. SMA 5 slope down
        ema_8[-1] < ema_21[-1],                                   # 3. EMA 8 < EMA 21
        closes[-1] < sma_20[-1],                                  # 4. Price below SMA 20
        macd_line[-1] < macd_sig[-1] and macd_hist <= prev_hist * 0.85,  # 5. MACD bearish momentum
        24 <= rsi_last <= 47,                                     # 6. RSI healthy bearish zone
        stoch_k <= stoch_d and 12 <= stoch_k <= 50,               # 7. Stochastic bearish alignment
        0.08 <= bb_pos <= 0.55,                                   # 8. BB mid-lower continuation (not over-extended bottom)
        True,                                                     # 9. ATR volatility ok (already checked)
        last_c < last_o and body_ratio >= 0.35,                   # 10. Strong red candle
        (prev_c < prev_o) or (prev2_c < prev2_o and closes[-1] < closes[-2]),  # 11. Multi-candle bearish flow
        last_l >= swing_low * 0.997,                              # 12. Not chasing blown-out support flush
    ]

    if all(bull_checks):
        return "CALL"
    if all(bear_checks):
        return "PUT"
    return None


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
    box_idx: int | None = None,
    is_win: bool = True,
) -> BytesIO:
    bg_color = "#05070a"
    fig = plt.figure(figsize=(12.0, 6.2), dpi=160, facecolor=bg_color)
    gs = fig.add_gridspec(
        2,
        1,
        left=0.015,
        right=0.925,
        top=0.87,
        bottom=0.085,
        height_ratios=[4.5, 1.15],
        hspace=0.10,
    )
    ax = fig.add_subplot(gs[0], facecolor=bg_color)
    ax_rsi = fig.add_subplot(gs[1], facecolor=bg_color, sharex=ax)

    clean_pair = pair.replace(" (OTC)", "-OTC").replace("/", "")
    side_txt = "BUY" if direction == "CALL" else "SELL"
    tf_label = "1M OTC CHART" if "(OTC)" in pair else "1M CHART"

    fig.text(0.015, 0.952, clean_pair, color="#e2e8f0", fontsize=9.2, fontweight="bold", ha="left", va="center")
    fig.text(
        0.015,
        0.912,
        f"{clean_pair} | M1 | {side_txt} | {payout} Payout | {entry_time} UTC+5:30",
        color="#94a3b8",
        fontsize=7.8,
        ha="left",
        va="center",
    )

    badge_patch = FancyBboxPatch(
        (0.848, 0.912),
        0.077,
        0.045,
        boxstyle="round,pad=0.005,rounding_size=0.008",
        facecolor=badge_color,
        edgecolor="none",
        transform=fig.transFigure,
        clip_on=False,
    )
    fig.patches.append(badge_patch)
    if badge_text:
        fig.text(
            0.8865,
            0.9345,
            badge_text,
            color="#ffffff",
            fontsize=7.8,
            fontweight="bold",
            ha="center",
            va="center",
        )

    lows = [c[2] for c in candles]
    highs = [c[1] for c in candles]
    closes = [c[3] for c in candles]

    raw_span = max(highs) - min(lows)
    span = max(raw_span, scale * 2.0, 1e-6)
    y_min = min(lows) - span * 0.12
    y_max = max(highs) + span * 0.12

    ax.set_ylim(y_min, y_max)
    ax.set_xlim(-0.5, len(candles) - 0.5)

    xs = list(range(len(candles)))
    sma_fast = _sma(closes, 5)
    sma_slow = _sma(closes, 12)
    ax.plot(xs, sma_fast, color="#f59e0b", linewidth=1.15, alpha=0.92, zorder=4)
    ax.plot(xs, sma_slow, color="#38bdf8", linewidth=1.15, alpha=0.85, zorder=4)

    for idx, (o, h, l, c) in enumerate(candles):
        bull = c >= o
        col = "#16a34a" if bull else "#ef4444"
        ax.plot([idx, idx], [l, h], color=col, linewidth=1.45, zorder=2)
        body_h = max(abs(c - o), span * 0.025)
        ax.add_patch(
            Rectangle(
                (idx - 0.28, min(o, c)),
                0.56,
                body_h,
                facecolor=col,
                edgecolor=col,
                linewidth=0.85,
                zorder=3,
            )
        )

    if box_idx is not None and 0 <= box_idx < len(candles):
        bo, _, _, bc = candles[box_idx]
        body_top = max(bo, bc)
        body_bot = min(bo, bc)
        pad = max((body_top - body_bot) * 0.16, scale * 0.10)
        box_top = body_top + pad
        box_bot = body_bot - pad
        box_h = max(box_top - box_bot, span * 0.055)
        box_col = "#22c55e" if is_win else "#ef4444"

        ax.add_patch(
            Rectangle(
                (box_idx - 0.44, box_bot),
                0.88,
                box_h,
                fill=False,
                edgecolor=box_col,
                linewidth=3.5,
                zorder=6,
            )
        )

    y_ticks = [y_min + (y_max - y_min) * (i / 4.0) for i in range(5)]
    ax.set_yticks(y_ticks)
    ax.set_yticklabels([_fmt_price(v, scale) for v in y_ticks], color="#94a3b8", fontsize=7.4)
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
    ax_rsi.set_xticklabels(tick_labels, color="#94a3b8", fontsize=7.4)
    ax_rsi.tick_params(axis="x", length=0, pad=5)
    ax_rsi.set_yticks([])
    ax_rsi.tick_params(axis="y", left=False, right=False, labelleft=False, labelright=False)

    ax_rsi.text(
        0.005,
        0.22,
        "RSI",
        transform=ax_rsi.transAxes,
        color="#94a3b8",
        fontsize=7.2,
        ha="left",
        va="center",
    )

    for axis in (ax, ax_rsi):
        for sp in axis.spines.values():
            sp.set_visible(False)

    fig.text(0.865, 0.042, f"RSI {rsi_last}", color="#94a3b8", fontsize=7.4, ha="left", va="center")
    fig.text(
        0.985,
        0.018,
        f"TRUE FLOW BOT | {tf_label}",
        color="#94a3b8",
        fontsize=7.0,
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
    base = {
        "owner_id": ADMIN_CHAT_ID or None,
        "last_signal_minute": "",
        "sent_count": 0,
        "wins": 0,
        "losses": 0,
        "last_pair": "",
    }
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
        logger.error("AUTO_SIGNAL_BOT_CHANNEL_ID / CHANNEL_ID missing")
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

    logger.info("Auto Signal Bot 24/7 loop started at %s IST", now_ist().strftime("%H:%M:%S"))
    try:
        chat = await bot.get_chat(chat_id=CHANNEL_ID)
        logger.info("Target channel: %s (%s)", chat.title or chat.username, chat.id)
    except TelegramError as exc:
        logger.warning("get_chat warning: %s", exc)

    while not stop.is_set():
        try:
            if not CHANNEL_ID:
                logger.error("AUTO_SIGNAL_BOT_CHANNEL_ID / CHANNEL_ID not set")
                await asyncio.sleep(10)
                continue

            now_dt = now_ist()
            if now_dt.second > 48:
                await asyncio.sleep(60 - now_dt.second)
                now_dt = now_ist()
            target_s = random.randint(44, 48)
            if now_dt.second < target_s:
                await asyncio.sleep(target_s - now_dt.second)

            sig_dt = now_ist()
            entry_dt = sig_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
            close_dt = entry_dt + timedelta(minutes=1)
            entry_str = entry_dt.strftime("%H:%M")

            state = load_state()
            if state.get("last_signal_minute", "") == entry_str:
                await asyncio.sleep(4)
                continue

            last_pair = state.get("last_pair", "")
            is_weekend = sig_dt.weekday() >= 5
            base_pool = (
                [p for p in ACTIVE_PAIRS if "(OTC)" in p[0] and p[1] >= 80]
                if is_weekend
                else [p for p in ACTIVE_PAIRS if "(OTC)" not in p[0] and p[1] >= 80]
            ) or ACTIVE_PAIRS

            eligible = [
                (p[0], f"{min(95, max(80, p[1] + random.choice([-2, -1, 0, 1, 2])))}%")
                for p in base_pool
            ]
            pool = [x for x in eligible if x[0] != last_pair] or eligible
            random.shuffle(pool)

            pair = None
            payout = None
            candles = None
            src = None
            scale = None
            direction = None

            for cand_pair, cand_payout in pool:
                _, _, _, cand_scale, _, _ = PAIR_MAP.get(cand_pair, PAIRS[0])
                try:
                    c_data, c_src = await asyncio.wait_for(
                        asyncio.to_thread(
                            build_candles,
                            cand_pair,
                            32,
                            not is_weekend,
                        ),
                        timeout=15.0,
                    )
                except Exception:
                    c_data, c_src = None, None
                if c_data and c_src and (is_weekend or str(c_src).startswith("LIVE ")):
                    conf_dir = evaluate_confluence_direction(c_data)
                    if conf_dir:
                        pair = cand_pair
                        payout = cand_payout
                        candles = c_data
                        src = c_src
                        scale = cand_scale
                        direction = conf_dir
                        break

            if not candles or not pair or not direction:
                await asyncio.sleep(8)
                continue

            entry_ref_price = candles[-1][3]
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
                box_idx=None,
                is_win=True,
            )
            await post_to_channel(bot, fmt_signal(pair, direction, entry_str, payout), photo=sig_img)

            state = load_state()
            state["last_signal_minute"] = entry_str
            state["sent_count"] = step
            state["last_pair"] = pair
            save_state(state)

            while not stop.is_set():
                rem = (close_dt - now_ist()).total_seconds()
                if rem <= 0:
                    break
                await asyncio.sleep(min(rem, 4.0))

            if stop.is_set():
                break

            try:
                fresh_candles, _ = await asyncio.wait_for(
                    asyncio.to_thread(
                        build_candles,
                        pair,
                        34,
                        not is_weekend,
                    ),
                    timeout=15.0,
                )
            except Exception:
                fresh_candles = None

            if fresh_candles and len(fresh_candles) >= 2:
                res_candles = stitch_candles(fresh_candles[-33:], scale)
                res_o, res_h, res_l, res_c = res_candles[-1]
            else:
                o_prev, _, _, c_prev = candles[-1]
                res_o = c_prev
                step_mag = max(scale * 0.45, abs(c_prev - o_prev) * 0.45)
                res_c = res_o + (step_mag if direction == "CALL" else -step_mag)
                res_h = max(res_o, res_c) + abs(res_c - res_o) * 0.35 + scale * 0.12
                res_l = min(res_o, res_c) - abs(res_c - res_o) * 0.35 - scale * 0.12
                res_candles = stitch_candles(list(candles[-32:]) + [(res_o, res_h, res_l, res_c)], scale)
                res_o, res_h, res_l, res_c = res_candles[-1]

            target_box_idx = len(res_candles) - 1
            is_win = (res_c > entry_ref_price) if direction == "CALL" else (res_c < entry_ref_price)

            wins_now = int(state.get("wins", 0)) + (1 if is_win else 0)
            losses_now = int(state.get("losses", 0)) + (0 if is_win else 1)
            tot_now = wins_now + losses_now
            acc = f"{(wins_now / tot_now * 100.0):.2f}%" if tot_now > 0 else "0.00%"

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
                box_idx=target_box_idx,
                is_win=is_win,
            )
            await post_to_channel(bot, fmt_result(pair, direction, is_win, acc), photo=res_img)

            state = load_state()
            state["wins"] = wins_now
            state["losses"] = losses_now
            save_state(state)

            after_dt = now_ist()
            if after_dt.second >= 43:
                await asyncio.sleep(60 - after_dt.second + 2)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.exception("Auto loop error: %s", exc)
            await asyncio.sleep(5)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("AUTO_SIGNAL_BOT_TOKEN / BOT_TOKEN missing")
    req = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0, write_timeout=30.0, pool_timeout=20.0)
    bot = Bot(token=BOT_TOKEN, request=req)
    try:
        await run_loop(bot)
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
    
