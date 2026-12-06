
import asyncio
import os
from io import BytesIO

from playwright.async_api import async_playwright
from telegram import Bot

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHANNEL_ID = os.getenv("CHANNEL_ID")

PAIRS = [
    "FX:EURUSD",
    "FX:GBPUSD",
    "FX:USDJPY",
    "FX:AUDUSD",
    "FX:USDCAD",
    "FX:USDCHF",
    "FX:NZDUSD",
    "FX:EURGBP",
    "FX:EURJPY",
    "FX:GBPJPY",
]

async def main():

    if not BOT_TOKEN or not CHANNEL_ID:
        raise RuntimeError("Telegram secrets missing")

    async with Bot(token=BOT_TOKEN) as bot:

        async with async_playwright() as p:

            browser = await p.chromium.launch(
                headless=True
            )

            page = await browser.new_page(
                viewport={
                    "width": 1536,
                    "height": 900
                },
                device_scale_factor=1
            )

            for symbol in PAIRS:

                try:
                    url = (
                        "https://www.tradingview.com/chart/"
                        f"?symbol={symbol}&interval=1"
                    )

                    print("Opening:", symbol)

                    await page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=60000
                    )

                    await page.wait_for_timeout(12000)

                    screenshot = await page.screenshot(
                        full_page=False,
                        type="png"
                    )

                    photo = BytesIO(screenshot)
                    photo.name = f"{symbol.replace(':', '_')}.png"

                    await bot.send_photo(
                        chat_id=CHANNEL_ID,
                        photo=photo,
                        caption=(
                            f"📊 {symbol}\n"
                            "TradingView | 1 Minute Chart\n"
                            "Actual chart screenshot"
                        )
                    )

                    print("Sent:", symbol)

                except Exception as error:
                    print("Error:", symbol, error)

            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
