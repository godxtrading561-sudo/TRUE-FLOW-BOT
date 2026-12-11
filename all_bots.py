import asyncio
import logging
import os

from telegram import Bot
from telegram.request import HTTPXRequest

import autosignalbot
import forexbot
import futuresignalbot

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("all_bots_controller")

ADMIN_ID = (os.getenv("ADMIN_ID") or "").strip()


def _make_bot(token: str) -> Bot | None:
    token = (token or "").strip()
    if not token:
        return None
    req = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0)
    return Bot(token=token, request=req)


async def _run_single(name: str, token: str, runner) -> None:
    bot = _make_bot(token)
    if bot is None:
        logger.warning("%s skipped: token not set.", name)
        return
    try:
        await runner(bot)
    finally:
        await bot.shutdown()


async def main() -> None:
    if ADMIN_ID:
        logger.info("Controller ADMIN_ID configured: %s", ADMIN_ID)

    tasks = [
        asyncio.create_task(_run_single("AutoSignalBot", autosignalbot.BOT_TOKEN, autosignalbot.run_loop)),
        asyncio.create_task(_run_single("FutureSignalBot", futuresignalbot.BOT_TOKEN, futuresignalbot.run_loop)),
        asyncio.create_task(_run_single("ForexBot", forexbot.BOT_TOKEN, forexbot.run_loop)),
    ]
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(main())
