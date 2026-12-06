
import asyncio
from pathlib import Path
from datetime import datetime, timezone

from playwright.async_api import async_playwright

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

OUTPUT = Path("screenshots")
OUTPUT.mkdir(exist_ok=True)


async def capture(browser, symbol, index):
    page = await browser.new_page(
        viewport={"width": 1360, "height": 900},
        device_scale_factor=1
    )

    try:
        url = (
            "https://www.tradingview.com/chart/"
            f"?symbol={symbol}"
        )

        await page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=45000
        )

        await page.wait_for_timeout(12000)

        timestamp = datetime.now(
            timezone.utc
        ).strftime("%Y%m%d_%H%M%S")

        safe_name = symbol.replace(":", "_")

        filename = (
            OUTPUT /
            f"{timestamp}_{index}_{safe_name}.png"
        )

        await page.screenshot(
            path=str(filename),
            full_page=False
        )

        print(f"Captured: {filename}")

    except Exception as error:
        print(f"Failed {symbol}: {error}")

    finally:
        await page.close()


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True
        )

        for index, symbol in enumerate(PAIRS, 1):
            await capture(browser, symbol, index)

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
