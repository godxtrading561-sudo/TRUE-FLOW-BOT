import os
import time
import requests
import yfinance as yf
import pandas as pd
import mplfinance as mpf

BOT_TOKEN = os.environ.get("BOT_TOKEN")
DEFAULT_CHANNEL_ID = os.environ.get("CHANNEL_ID")
BASE_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"

PROFIT_IMAGE = "Profit on Neon Green.png"
LOSS_IMAGE = "file_00000000a0856211ba6ec52dcffa17389.png"

PAIRS = {
    "AUDCAD": "AUDCAD=X",
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "USDJPY=X",
    "AUDUSD": "AUDUSD=X"
}

TIMEFRAME_LABEL = "1 Minute"
YF_INTERVAL = "1m"
EXPIRY_SECONDS = 60
ADVANCE_LEAD_SECONDS = 22   # Rule 7: 20-25 sec pehle Telegram par bheje taki log trade le sakein
TRADE_GAP_SECONDS = 300     # Rule 7: Har trade ke beech 5 min (300 sec) ka gap

def get_target_channels():
    channels = set()
    if DEFAULT_CHANNEL_ID:
        channels.add(str(DEFAULT_CHANNEL_ID).strip())
    try:
        resp = requests.get(f"{BASE_URL}/getUpdates", timeout=10).json()
        for item in resp.get("result", []):
            for key in ["my_chat_member", "channel_post", "message"]:
                if key in item and "chat" in item[key]:
                    chat = item[key]["chat"]
                    if chat.get("type") == "channel":
                        channels.add(str(chat["id"]))
    except Exception as e:
        print("Channel scan error:", e)
    return list(channels)

def send_photo_to_all(photo_path, caption):
    channels = get_target_channels()
    for chat_id in channels:
        try:
            with open(photo_path, "rb") as img:
                requests.post(
                    f"{BASE_URL}/sendPhoto",
                    data={"chat_id": chat_id, "caption": caption},
                    files={"photo": img},
                    timeout=20
                )
        except Exception as e:
            print(f"Failed to send to {chat_id}:", e)

def analyze_pair(pair_name, ticker):
    df = yf.download(ticker, period="1d", interval=YF_INTERVAL, progress=False)
    if df is None or len(df) < 30:
        return None, None

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df = df.dropna().tail(45).copy()
    close = df["Close"]

    ema9 = close.ewm(span=9, adjust=False).mean()
    ema21 = close.ewm(span=21, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, 1e-9)
    rsi = 100 - (100 / (1 + rs))

    last_close = float(close.iloc[-1])
    last_open = float(df["Open"].iloc[-1])
    last_ema9 = float(ema9.iloc[-1])
    last_ema21 = float(ema21.iloc[-1])
    last_rsi = float(rsi.iloc[-1])

    direction = None
    if last_ema9 > last_ema21 and 52 <= last_rsi <= 68 and last_close > last_open:
        direction = "🟢 CALL"
    elif last_ema9 < last_ema21 and 32 <= last_rsi <= 48 and last_close < last_open:
        direction = "🔴 PUT"

    return direction, df

def create_laptop_chart(df, pair_name, filename="chart.png"):
    mc = mpf.make_marketcolors(up="#00ff88", down="#ff3b5c", edge="inherit", wick="inherit")
    style = mpf.make_mpf_style(base_mpf_style="nightclouds", marketcolors=mc, gridstyle=":", y_on_right=True)
    mpf.plot(
        df,
        type="candle",
        style=style,
        title=f"\nTRUE FLOW BOT  |  {pair_name}  |  {TIMEFRAME_LABEL}",
        ylabel="Price",
        figsize=(19.2, 10.8),
        savefig=dict(fname=filename, dpi=100, bbox_inches="tight")
    )

def run_bot(max_runtime_minutes=330):
    start_time = time.time()
    last_trade_time = 0.0

    while (time.time() - start_time) < max_runtime_minutes * 60:
        elapsed_since_trade = time.time() - last_trade_time
        if last_trade_time > 0 and elapsed_since_trade < TRADE_GAP_SECONDS:
            time.sleep(min(15, TRADE_GAP_SECONDS - elapsed_since_trade))
            continue

        for pair_name, ticker in PAIRS.items():
            elapsed_since_trade = time.time() - last_trade_time
            if last_trade_time > 0 and elapsed_since_trade < TRADE_GAP_SECONDS:
                break

            try:
                direction, df = analyze_pair(pair_name, ticker)
                if direction and df is not None:
                    create_laptop_chart(df, pair_name, "chart.png")

                    signal_text = (
                        f"📊 TRADE SIGNAL SETUP\n\n"
                        f"PAIR NAME -: {pair_name}\n\n"
                        f"TIME FRAME -: {TIMEFRAME_LABEL}\n\n"
                        f"DIRECTION -: {direction}\n\n"
                        f"⏳ ENTRY WINDOW -: Get Ready (~{ADVANCE_LEAD_SECONDS}s Pre-Alert)\n\n"
                        f"⚠️ MONEY MANAGEMENT RULE:\n"
                        f"Always use proper risk management (Max 2% to 5% of your total capital per trade). "
                        f"Stick to a disciplined martingale plan only if your strategy requires it, and never chase losses blindly! 🚀💰"
                    )
                    send_photo_to_all("chart.png", signal_text)

                    # 20-25 sec ka window taaki members trade le sakein, phir entry price capture aur expiry wait
                    time.sleep(ADVANCE_LEAD_SECONDS)

                    df_entry = yf.download(ticker, period="1d", interval=YF_INTERVAL, progress=False)
                    if isinstance(df_entry.columns, pd.MultiIndex):
                        df_entry.columns = df_entry.columns.get_level_values(0)
                    entry_price = float(df_entry["Close"].dropna().iloc[-1])

                    time.sleep(EXPIRY_SECONDS)

                    df_after = yf.download(ticker, period="1d", interval=YF_INTERVAL, progress=False)
                    if isinstance(df_after.columns, pd.MultiIndex):
                        df_after.columns = df_after.columns.get_level_values(0)
                    exit_price = float(df_after["Close"].dropna().iloc[-1])

                    is_win = (exit_price > entry_price) if "CALL" in direction else (exit_price < entry_price)

                    if is_win:
                        result_line = "🟢 PROFIT (ITM)"
                        accuracy_line = "Direct Win"
                        result_img = PROFIT_IMAGE
                    else:
                        result_line = "🔴 LOSS (OTM)"
                        accuracy_line = "OTM — Follow Money Management"
                        result_img = LOSS_IMAGE

                    result_text = (
                        f"📊 TRADE RESULT UPDATE\n\n"
                        f"TRADE RESULT -: {result_line}\n\n"
                        f"TRADE ACCURACY -: {accuracy_line}\n\n"
                        f"💡 PRO TIP: Market mein losses bhi trading ka part hote hain. "
                        f"Proper money management (2%-5%) aur compound discipline hi long-term success ki key hai! 🚀💰"
                    )
                    send_photo_to_all(result_img, result_text)

                    last_trade_time = time.time()
                    break
            except Exception as e:
                print(f"Error on {pair_name}:", e)
        time.sleep(20)

if __name__ == "__main__":
    run_bot()
