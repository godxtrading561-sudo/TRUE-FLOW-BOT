import asyncio
import importlib
import logging
import os
import signal
from telegram import Bot
from telegram.request import HTTPXRequest
from bot_controller import run_controller

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("all_bots")

BOT_CONFIGS = [
    {
        "name": "auto_bot",
        "module": "autosignalbot",
        "token_envs": ["AUTO_SIGNAL_BOT_TOKEN", "BOT_TOKEN"],
        "channel_envs": ["AUTO_SIGNAL_BOT_CHANNEL_ID", "CHANNEL_ID"],
        "channel_attr": "CHANNEL_ID",
    },
    {
        "name": "future_bot",
        "module": "futuresignalbot",
        "token_envs": ["FUTURE_BOT_TOKEN", "BOT_TOKEN"],
        "channel_envs": ["FUTURE_SIGNAL_BOT_CHANNEL_ID", "FUTURE_CHANNEL_ID", "CHANNEL_ID"],
        "channel_attr": "CHANNEL_ID",
    },
    {
        "name": "forex_bot",
        "module": "forexbot",
        "token_envs": ["FOREX_BOT_TOKEN", "BOT_TOKEN"],
        "channel_envs": ["FOREX_CHANNEL_ID", "CHANNEL_ID"],
        "channel_attr": "CHANNEL_ID",
    },
]


def _first_env(names: list[str]) -> str:
    for n in names:
        val = os.getenv(n, "").strip()
        if val:
            return val
    return ""


async def _supervise_one(cfg: dict, stop: asyncio.Event) -> None:
    name = cfg["name"]
    token = _first_env(cfg["token_envs"])
    channel_id = _first_env(cfg["channel_envs"])

    if not token:
        logger.error("[%s] Token missing (%s)", name, ", ".join(cfg["token_envs"]))
        return

    mod = importlib.import_module(cfg["module"])
    if channel_id and hasattr(mod, cfg["channel_attr"]):
        setattr(mod, cfg["channel_attr"], channel_id)

    req = HTTPXRequest(
        connect_timeout=20.0,
        read_timeout=30.0,
        write_timeout=30.0,
        pool_timeout=20.0,
    )
    bot = Bot(token=token, request=req)

    try:
        while not stop.is_set():
            try:
                logger.info("[%s] Starting loop...", name)
                await mod.run_loop(bot)
                break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("[%s] Loop crashed: %s — restarting in 5s", name, exc)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
    finally:
        try:
            await bot.shutdown()
        except Exception:
            pass
        logger.info("[%s] Stopped cleanly.", name)


async def _supervise_controller(stop: asyncio.Event) -> None:
    controller_token = _first_env(["CONTROLLER_BOT_TOKEN", "BOT_TOKEN"])
    if not controller_token:
        logger.error("[controller] BOT_TOKEN missing")
        return

    while not stop.is_set():
        try:
            logger.info("[controller] Starting controller loop...")
            await run_controller(controller_token)
            break
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.exception("[controller] Controller crashed: %s — restarting in 5s", exc)
            try:
                await asyncio.wait_for(stop.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                pass


async def main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    tasks = [asyncio.create_task(_supervise_one(cfg, stop), name=cfg["name"]) for cfg in BOT_CONFIGS]
    tasks.append(asyncio.create_task(_supervise_controller(stop), name="bot_controller"))

    try:
        await asyncio.gather(*tasks)
    finally:
        stop.set()
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
