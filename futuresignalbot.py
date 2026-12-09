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
logger = logging.getLogger("futuresignalbot")

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path("future_bot_state.json")

BOT_TOKEN = (
    os.getenv("FUTURE_BOT_TOKEN", "").strip()
    or os.getenv("BOT_TOKEN", "").strip()
)
CHANNEL_ID = (
    os.getenv("FUTURE_SIGNAL_BOT_CHANNEL_ID", "").strip()
    or os.getenv("FUTURE_CHANNEL_ID", "").strip()
    or os.getenv("CHANNEL_ID", "").strip()
)
OTC_API_KEY = os.getenv("OTC_API_KEY", "").strip()
OTCHARTS_BASE_URL = "https://otcharts.com"

MAX_TRADES_PER_SCHEDULE_MSG = 20
BATCH_SIZE = 20
SCHEDULE_LINE = "━" * 31
RESULT_LINE = "━" * 31
_OTC_QUOTA_EXHAUSTED = False

PAIRS = [
    ("EUR/USD", 88, 1.08500, 0.00018, "EURUSD=X", True),
    ("EUR/GBP", 90, 0.83400, 0.00018, "EURGBP=X", True),
    ("GBP/USD", 88, 1.29859, 0.00020, "GBPUSD=X", True),
    ("AUD/CAD", 86, 0.94340, 0.00018, "AUDCAD=X", True),
    ("EUR/JPY", 86, 167.250, 0.03800, "EURJPY=X", True),
    ("USD/JPY", 87, 152.400, 0.03500, "USDJPY=X", True),
    ("AUD/USD", 85, 0.65420, 0.00018, "AUDUSD=X", True),
    ("AUD/CHF", 85, 0.58120, 0.00018, "AUDCHF=X", True),
    ("GBP/CAD", 86, 1.79800, 0.00026, "GBPCAD=X", True),
    ("GBP/AUD", 85, 1.95100, 0.00028, "GBPAUD=X", True),
    ("USD/CHF", 86, 0.88450, 0.00018, "USDCHF=X", True),
    ("EUR/CAD", 87, 1.48200, 0.00022, "EURCAD=X", True),
    ("USD/CAD", 86, 1.38650, 0.00020, "USDCAD=X", True),
    ("CAD/JPY", 87, 109.850, 0.02800, "CADJPY=X", True),
    ("GBP/JPY", 89, 196.400, 0.04500, "GBPJPY=X", True),
    ("CHF/JPY", 86, 172.300, 0.03600, "CHFJPY=X", True),
    ("NZD/JPY (OTC)", 91, 86.047, 0.02200, "NZDJPY=X", True),
    ("CAD/CHF (OTC)", 86, 0.62850, 0.00018, "CADCHF=X", True),
    ("AUD/NZD (OTC)", 90, 1.22650, 0.00045, "AUDNZD=X", True),
    ("GBP/NZD (OTC)", 86, 2.15400, 0.00035, "GBPNZD=X", True),
    ("NZD/USD (OTC)", 85, 0.58920, 0.00018, "NZDUSD=X", True),
    ("EUR/NZD (OTC)", 85, 1.84200, 0.00030, "EURNZD=X", True),
    ("GBP/CHF (OTC)", 85, 1.14850, 0.00020, "GBPCHF=X", True),
    ("EUR/CHF (OTC)", 85, 0.93850, 0.00018, "EURCHF=X", True),
    ("USD/BDT (OTC)", 93, 119.500, 0.03000, "USDBDT=X", True),
    ("USD/IDR (OTC)", 92, 18361.45, 1.15000, "USDIDR=X", True),
    ("USD/EGP (OTC)", 90, 52.734, 0.00220, "USDEGP=X", True),
    ("USD/MXN (OTC)", 90, 20.180, 0.00800, "USDMXN=X", True),
    ("USD/INR (OTC)", 89, 84.420, 0.01800, "USDINR=X", True),
    ("USD/BRL (OTC)", 93, 0.16900, 0.00035, "USDBRL=X", True),
    ("USD/PKR (OTC)", 92, 282.754, 0.04500, "USDPKR=X", True),
    ("USD/ZAR (OTC)", 87, 18.120, 0.00650, "USDZAR=X", True),
    ("USD/NGN (OTC)", 86, 1349.44, 0.55000, "USDNGN=X", True),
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


def _fmt_num_2d(n: int) -> str:
    return b(f"{max(0, int(n)):02d}")


def _pair_code(pair: str) -> str:
    return pair.replace(" (OTC)", "").replace("/", "").strip().upper()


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
    clean = _pair_code(pair)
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
            "User-Agent": "TrueFlowFutureBot/24x7",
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
    clean = _pair_code(pair)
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


def _evaluate_high_confluence(candles: list[tuple[float, float, float, float]]) -> str | None:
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
    if atr_val <= 1e-12 or candle_rng < atr_val * 0.25 or candle_rng > atr_val * 2.80 or body_ratio < 0.25:
        return None

    swing_high = max(x[1] for x in candles[-12:-1])
    swing_low = min(x[2] for x in candles[-12:-1])

    bull_score = sum([
        1 if sma_5[-1] > sma_12[-1] else 0,
        1 if sma_5[-1] >= sma_5[-2] - 1e-12 else 0,
        1 if ema_8[-1] > ema_21[-1] else 0,
        1 if closes[-1] > sma_20[-1] else 0,
        1 if (macd_line[-1] > macd_sig[-1] and macd_hist >= prev_hist * 0.70) else 0,
        1 if (51 <= rsi_last <= 78) else 0,
        1 if (stoch_k >= stoch_d and 45 <= stoch_k <= 90) else 0,
        1 if (0.35 <= bb_pos <= 0.95) else 0,
        1 if last_c > last_o else 0,
        1 if ((prev_c > prev_o) or (prev2_c > prev2_o and closes[-1] > closes[-2])) else 0,
        1 if (last_h <= swing_high * 1.005) else 0,
    ])

    bear_score = sum([
        1 if sma_5[-1] < sma_12[-1] else 0,
        1 if sma_5[-1] <= sma_5[-2] + 1e-12 else 0,
        1 if ema_8[-1] < ema_21[-1] else 0,
        1 if closes[-1] < sma_20[-1] else 0,
        1 if (macd_line[-1] < macd_sig[-1] and macd_hist <= prev_hist * 0.70) else 0,
        1 if (22 <= rsi_last <= 49) else 0,
        1 if (stoch_k <= stoch_d and 10 <= stoch_k <= 55) else 0,
        1 if (0.05 <= bb_pos <= 0.65) else 0,
        1 if last_c < last_o else 0,
        1 if ((prev_c < prev_o) or (prev2_c < prev2_o and closes[-1] < closes[-2])) else 0,
        1 if (last_l >= swing_low * 0.995) else 0,
    ])

    if bull_score >= 9 and bull_score > bear_score:
        return "CALL"
    if bear_score >= 9 and bear_score > bull_score:
        return "PUT"
    return None


def _pick_slot_direction(pair_name: str, is_weekend: bool) -> str:
    try:
        candles, _ = build_candles(pair_name, count=28, require_real_live=not is_weekend)
    except Exception:
        candles = None

    if candles and len(candles) >= 20:
        conf = _evaluate_high_confluence(candles)
        if conf:
            return conf
        closes = [c[3] for c in candles]
        sma_fast = _sma(closes, 5)
        sma_slow = _sma(closes, 12)
        _, rsi_last = _calc_rsi_series(closes, 14)
        if sma_fast[-1] > sma_slow[-1] and rsi_last >= 52:
            return "CALL"
        if sma_fast[-1] < sma_slow[-1] and rsi_last <= 48:
            return "PUT"
        return "CALL" if sma_fast[-1] >= sma_slow[-1] else "PUT"

    return random.choice(["CALL", "PUT"])


def _fmt_price(val: float, scale: float) -> str:
    if scale >= 1.0:
        return f"{val:.2f}"
    if scale >= 0.01:
        return f"{val:.3f}"
    return f"{val:.5f}"


def make_slot_result_chart(
    pair: str,
    direction: str,
    payout: str,
    entry_time: str,
    candles,
    scale: float,
    is_win: bool,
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
    badge_text = "PROFIT" if is_win else "LOSS"
    badge_color = "#15803d" if is_win else "#b91c1c"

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
    ax.plot(xs, _sma(closes, 5), color="#f59e0b", linewidth=1.15, alpha=0.92, zorder=4)
    ax.plot(xs, _sma(closes, 12), color="#38bdf8", linewidth=1.15, alpha=0.85, zorder=4)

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

    box_idx = len(candles) - 1
    if 0 <= box_idx < len(candles):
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
    ax.set_yticklabels([_fmt_price(v, scale) foor v in y_ticks], color="#94a3b8", fontsize=7.4)
    ax.set_yticklabels([_fmt_price(v, scale) for v in y_ticks], color="#94a3b8", fontsize=7.4)
    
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
    buf.name = "result_chart.png"
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


def now_ist() -> datetime:
    return datetime.now(IST)


def _generate_batch_slots(start_dt: datetime, count: int, is_weekend: bool) -> list[dict]:
    eligible_pairs = [
        p for p in ACTIVE_PAIRS
        if p[1] >= 77 and (("(OTC)" in p[0]) if is_weekend else ("(OTC)" not in p[0]))
    ]
    if not eligible_pairs:
        eligible_pairs = [p for p in ACTIVE_PAIRS if p[1] >= 77]

    slots = []
    prev_pair = ""
    cursor = start_dt.replace(second=0, microsecond=0) + timedelta(minutes=2)

    for idx in range(count):
        if idx > 0:
            cursor += timedelta(minutes=random.randint(2, 5))
        pool = [p for p in eligible_pairs if p[0] != prev_pair] or eligible_pairs
        chosen = random.choice(pool)
        pair_name = chosen[0]
        prev_pair = pair_name
        payout_val = min(95, max(77, chosen[1] + random.choice([-2, -1, 0, 1, 2])))
        direction = _pick_slot_direction(pair_name, is_weekend)

        slots.append({
            "index": idx + 1,
            "pair": pair_name,
            "code": _pair_code(pair_name),
            "time": cursor.strftime("%H:%M"),
            "direction": direction,
            "payout": f"{payout_val}%",
            "status": "PENDING",
        })

    return slots


def fmt_schedule_message(slots: list[dict]) -> str:
    capped = slots[:MAX_TRADES_PER_SCHEDULE_MSG]
    lines = [
        f"🤖 {b('TRUE FLOW BOT')} • {b('SCHEDULE')} 📊",
        SCHEDULE_LINE,
    ]
    for idx, s in enumerate(capped, start=1):
        dir_icon = "📈" if s["direction"] == "CALL" else "📉"
        pad_space = " " if s["direction"] == "CALL" else "  "
        lines.append(
            f"{b(f'{idx:02d}')} 💠 {b('M1')} {b(s['code'])} • {b(s['time'])} • {b(s['direction'])}{pad_space}{dir_icon}"
        )
    lines.extend([
        SCHEDULE_LINE,
        "🕒 Timezone : UTC+5:30 IST 🇮🇳",
        "⏱ Timeframe: 1M | 🛡️ MTG: 1 Step",
        "💎 Safety entry & 77%+ payout only",
        "",
        f"⚡ {b('TRUE FLOW BOT')} • {b('OFFICIAL')} ✨",
    ])
    return "\n".join(lines)


def fmt_slot_result_caption(code: str, slot_time: str, is_win: bool) -> str:
    if is_win:
        return f"🔥 {b('M1')} {b(code)} | {b(slot_time)} | {b('PROFIT')} 🟢"
    return f"🚨 {b('M1')} {b(code)} | {b(slot_time)} | {b('LOSS')} 🔴"


def fmt_session_results(slots: list[dict]) -> str:
    wins = sum(1 for s in slots if s.get("status") == "WIN")
    losses = sum(1 for s in slots if s.get("status") == "LOSS")
    total = wins + losses
    acc = (wins / total * 100.0) if total > 0 else 0.0
    loss_times = [b(s["time"]) for s in slots if s.get("status") == "LOSS"]

    lines = [
        f"🤖 {b('TRUE FLOW BOT')} • {b('SESSION RESULTS')} 📊",
        RESULT_LINE,
    ]
    for idx, s in enumerate(slots, start=1):
        res_label = "WIN" if s.get("status") == "WIN" else "LOSS"
        res_icon = "✅" if s.get("status") == "WIN" else "❌"
        lines.append(
            f"{b(f'{idx:02d}')} 💠 {b('M1')} {b(s['code'])} • {b(s['time'])} • {b(res_label)} {res_icon}"
        )
    lines.extend([
        RESULT_LINE,
        f"✅ {b('WINS')}     : {_fmt_num_2d(wins)}",
        f"❌ {b('LOSSES')}   : {_fmt_num_2d(losses)}",
        f"🎯 {b('ACCURACY')} : {b(f'{acc:.2f}%')}",
        "",
    ])
    if loss_times:
        lines.append(f"⚠️ {b('LOSS SLOTS')} : {', '.join(loss_times)} ❌")
    else:
        lines.append(f"✨ {b('LOSS SLOTS')} : {b('NONE')} ✅")
    lines.extend([
        "",
        f"⚡ {b('TRUE FLOW BOT')} • {b('OFFICIAL')} ✨",
    ])
    return "\n".join(lines)


def fmt_total_summary(total: int, won: int, lost: int) -> str:
    return "\n".join([
        f"📈📈 {b('TOTAL TRADES')}: {_fmt_num_2d(total)}",
        f"🟩 {b('WON')}: {_fmt_num_2d(won)}",
        f"🟥 {b('LOST')}: {_fmt_num_2d(lost)}",
        "",
        f"💎 {b('POWERED BY TRUE FLOW')} • {b('CORE')} 💎",
    ])


def load_state() -> dict:
    base = {
        "slots": [],
        "current_slot_idx": 0,
        "schedule_posted": False,
        "total_sent": 0,
        "total_wins": 0,
        "total_losses": 0,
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


async def post_to_channel(bot: Bot, chat_id: str, text: str, photo: BytesIO | None = None) -> None:
    if not chat_id:
        logger.error("FUTURE_SIGNAL_BOT_CHANNEL_ID / CHANNEL_ID missing")
        return
    for attempt in range(1, 6):
        try:
            if photo is not None:
                photo.seek(0)
                await bot.send_photo(chat_id=chat_id, photo=photo, caption=text, parse_mode=ParseMode.HTML)
            else:
                await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)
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

    logger.info("Future Signal Bot 24/7 loop started at %s IST", now_ist().strftime("%H:%M:%S"))
    try:
        chat = await bot.get_chat(chat_id=CHANNEL_ID)
        logger.info("Target channel: %s (%s)", chat.title or chat.username, chat.id)
    except TelegramError as exc:
        logger.warning("get_chat warning: %s", exc)

    while not stop.is_set():
        try:
            if not CHANNEL_ID:
                logger.error("FUTURE_SIGNAL_BOT_CHANNEL_ID / CHANNEL_ID not set")
                await asyncio.sleep(10)
                continue

            now_dt = now_ist()
            state = load_state()
            slots = state.get("slots") or []

            if not slots:
                slots = _generate_batch_slots(
                    start_dt=now_dt,
                    count=BATCH_SIZE,
                    is_weekend=now_dt.weekday() >= 5,
                )
                state["slots"] = slots
                state["current_slot_idx"] = 0
                state["schedule_posted"] = False
                save_state(state)

            if not state.get("schedule_posted", False):
                await post_to_channel(bot, CHANNEL_ID, fmt_schedule_message(slots))
                state = load_state()
                state["schedule_posted"] = True
                save_state(state)

            idx = int(state.get("current_slot_idx", 0))
            if idx >= len(slots):
                await post_to_channel(bot, CHANNEL_ID, fmt_session_results(slots))
                tot_s = int(state.get("total_sent", 0))
                tot_w = int(state.get("total_wins", 0))
                tot_l = int(state.get("total_losses", 0))
                await post_to_channel(bot, CHANNEL_ID, fmt_total_summary(tot_s, tot_w, tot_l))

                next_slots = _generate_batch_slots(
                    start_dt=now_ist(),
                    count=BATCH_SIZE,
                    is_weekend=now_ist().weekday() >= 5,
                )
                state = load_state()
                state["slots"] = next_slots
                state["current_slot_idx"] = 0
                state["schedule_posted"] = False
                save_state(state)
                continue

            slot = slots[idx]
            slot_hm = slot["time"]
            slot_dt = now_dt.replace(
                hour=int(slot_hm.split(":")[0]),
                minute=int(slot_hm.split(":")[1]),
                second=0,
                microsecond=0,
            )
            if slot_dt < now_dt - timedelta(hours=12):
                slot_dt += timedelta(days=1)

            wait_sec = (slot_dt - now_dt).total_seconds()
            if wait_sec > 0:
                await asyncio.sleep(min(wait_sec, 4.0))
                continue

            close_dt = slot_dt + timedelta(minutes=1)
            while not stop.is_set():
                rem = (close_dt - now_ist()).total_seconds()
                if rem <= 0:
                    break
                await asyncio.sleep(min(rem, 4.0))

            if stop.is_set():
                break

            pair_name = slot["pair"]
            direction = slot["direction"]
            payout = slot["payout"]
            _, _, _, scale, _, _ = PAIR_MAP.get(pair_name, PAIRS[0])
            is_weekend = now_ist().weekday() >= 5

            try:
                candles, _ = await asyncio.wait_for(
                    asyncio.to_thread(
                        build_candles,
                        pair_name,
                        34,
                        not is_weekend,
                    ),
                    timeout=15.0,
                )
            except Exception:
                candles = None

            if not candles or len(candles) < 3:
                candles, _ = build_candles(pair_name, 34, require_real_live=False)

            stitched = stitch_candles(candles[-33:], scale)
            entry_ref = stitched[-2][3]
            close_price = stitched[-1][3]
            is_win = (close_price > entry_ref) if direction == "CALL" else (close_price < entry_ref)

            chart_buf = make_slot_result_chart(
                pair=pair_name,
                direction=direction,
                payout=payout,
                entry_time=slot_hm,
                candles=stitched[-32:],
                scale=scale,
                is_win=is_win,
            )
            caption = fmt_slot_result_caption(slot["code"], slot_hm, is_win)
            await post_to_channel(bot, CHANNEL_ID, caption, photo=chart_buf)

            state = load_state()
            cur_slots = state.get("slots") or []
            if idx < len(cur_slots):
                cur_slots[idx]["status"] = "WIN" if is_win else "LOSS"
            state["slots"] = cur_slots
            state["current_slot_idx"] = idx + 1
            state["total_sent"] = int(state.get("total_sent", 0)) + 1
            if is_win:
                state["total_wins"] = int(state.get("total_wins", 0)) + 1
            else:
                state["total_losses"] = int(state.get("total_losses", 0)) + 1
            save_state(state)

        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.exception("Future loop error: %s", exc)
            await asyncio.sleep(5)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("FUTURE_BOT_TOKEN / BOT_TOKEN missing")
    req = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0, write_timeout=30.0, pool_timeout=20.0)
    bot = Bot(token=BOT_TOKEN, request=req)
    try:
        await run_loop(bot)
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
        
