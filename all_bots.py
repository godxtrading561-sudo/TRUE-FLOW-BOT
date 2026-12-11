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

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
CHANNEL_ID = (os.getenv("CHANNEL_ID") or "").strip()
ADMIN_ID = (os.getenv("ADMIN_ID") or "").strip()


async def _run_guarded(name: str, runner, bot: Bot) -> None:
    try:
        await runner(bot)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("%s crashed: %s", name, exc)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing")
    if not CHANNEL_ID:
        logger.warning("CHANNEL_ID missing in environment.")
    if ADMIN_ID:
        logger.info("Controller ADMIN_ID configured: %s", ADMIN_ID)

    autosignalbot.BOT_TOKEN = BOT_TOKEN
    futuresignalbot.BOT_TOKEN = BOT_TOKEN
    forexbot.BOT_TOKEN = BOT_TOKEN

    if CHANNEL_ID:
        autosignalbot.CHANNEL_ID = CHANNEL_ID
        futuresignalbot.CHANNEL_ID = CHANNEL_ID
        forexbot.CHANNEL_ID = CHANNEL_ID

    req = HTTPXRequest(connect_timeout=20.0, read_timeout=30.0)
    bot = Bot(token=BOT_TOKEN, request=req)
    try:
        await asyncio.gather(
            _run_guarded("AutoSignalBot", autosignalbot.run_loop, bot),
            _run_guarded("FutureSignalBot", futuresignalbot.run_loop, bot),
            _run_guarded("ForexBot", forexbot.run_loop, bot),
        )
    finally:
        await bot.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
