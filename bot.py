import os
import asyncio
from telegram import Bot
from telegram.constants import ParseMode

BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN")
CHANNEL_ID = os.getenv("CHANNEL_ID", "@your_signal_channel")

# Unicode styling constants
HEAVY_LINE = "━" * 20
EM_QUAD = "\u2003"  # U+2003

_BOLD_MAP = {
    **{chr(ord("A") + i): chr(0x1D400 + i) for i in range(26)},
    **{chr(ord("a") + i): chr(0x1D41A + i) for i in range(26)},
    **{chr(ord("0") + i): chr(0x1D7CE + i) for i in range(10)},
}


def to_math_bold(text: str) -> str:
    """Convert ASCII letters and digits into Mathematical Bold Unicode."""
    return "".join(_BOLD_MAP.get(ch, ch) for ch in text)


def format_signal_message(
    pair: str,
    direction: str,
    entry_time: str,
    expiry_time: str = "1 Min",
    payout: str = "80%+",
) -> str:
    """Format a signal post for the channel using Unicode Math Bold, heavy rules, and U+2003."""
    dir_clean = direction.strip().upper()
    dir_icon = "🟢" if dir_clean in ("CALL", "UP", "BUY") else "🔴"

    lines = [
        f"💎{EM_QUAD}{to_math_bold('TRUE FLOW SIGNAL')}{EM_QUAD}💎",
        HEAVY_LINE,
        f"📊{EM_QUAD}{to_math_bold('Pair')}: {to_math_bold(pair)}",
        f"🔼{EM_QUAD}{to_math_bold('Direction')}: {dir_icon}{EM_QUAD}{to_math_bold(dir_clean)}",
        f"🕒{EM_QUAD}{to_math_bold('Entry Time')}: {to_math_bold(entry_time)}",
        f"⏳{EM_QUAD}{to_math_bold('Expiry')}: {to_math_bold(expiry_time)}",
        f"⚡{EM_QUAD}{to_math_bold('Payout')}: {to_math_bold(payout)}",
        f"🇮🇳{EM_QUAD}{to_math_bold('Time Zone')}: {to_math_bold('UTC+5:30')}",
        HEAVY_LINE,
        f"🛡️{EM_QUAD}{to_math_bold('STRICT MONEY MANAGEMENT')}",
    ]
    return "\n".join(lines)


def format_result_message(
    pair: str,
    direction: str,
    is_win: bool,
    accuracy: str,
) -> str:
    """Format a trade result post for the channel in the locked result style."""
    dir_clean = direction.strip().upper()
    dir_icon = "🟢" if dir_clean in ("CALL", "UP", "BUY") else "🔴"

    if is_win:
        header = f"✅{EM_QUAD}{to_math_bold('TRADE RESULT — PROFIT (ITM)')}{EM_QUAD}✅"
        status_icon = "🟢"
        status_text = "PROFIT (ITM)"
    else:
        header = f"❌{EM_QUAD}{to_math_bold('TRADE RESULT — LOSS (OTM)')}{EM_QUAD}❌"
        status_icon = "🔴"
        status_text = "LOSS (OTM)"

    lines = [
        header,
        HEAVY_LINE,
        f"📊{EM_QUAD}{to_math_bold('Pair')}: {to_math_bold(pair)}",
        f"🔼{EM_QUAD}{to_math_bold('Direction')}: {dir_icon}{EM_QUAD}{to_math_bold(dir_clean)}",
        f"{status_icon}{EM_QUAD}{to_math_bold('Status')}: {to_math_bold(status_text)}",
        f"🇮🇳{EM_QUAD}{to_math_bold('Time Zone')}: {to_math_bold('UTC+5:30')}",
        f"🎯{EM_QUAD}{to_math_bold('Trade Accuracy')}: {to_math_bold(accuracy)}",
        HEAVY_LINE,
    ]
    return "\n".join(lines)


def format_performance_summary(
    total_signals: int,
    wins: int,
    losses: int,
    win_rate: str,
) -> str:
    """Format session performance summary for the channel."""
    lines = [
        f"📊{EM_QUAD}{to_math_bold('PERFORMANCE SUMMARY')}{EM_QUAD}⚡",
        HEAVY_LINE,
        f"📊{EM_QUAD}{to_math_bold('Total Signals')}: {to_math_bold(str(total_signals))}",
        f"✅{EM_QUAD}{to_math_bold('Wins')}: 🟢{EM_QUAD}{to_math_bold(str(wins))}",
        f"❌{EM_QUAD}{to_math_bold('Losses')}: 🔴{EM_QUAD}{to_math_bold(str(losses))}",
        f"🎯{EM_QUAD}{to_math_bold('Win Rate')}: {to_math_bold(win_rate)}",
        f"🇮🇳{EM_QUAD}{to_math_bold('Time Zone')}: {to_math_bold('UTC+5:30')}",
        HEAVY_LINE,
        f"🛡️{EM_QUAD}{to_math_bold('TRUE FLOW BOT')}",
    ]
    return "\n".join(lines)


async def send_to_channel(bot: Bot, target_channel_id: str, text: str) -> None:
    """Send only signals, results, or summaries to the signal channel."""
    await bot.send_message(
        chat_id=target_channel_id,
        text=text,
        parse_mode=ParseMode.HTML,
    )


async def send_private_alert(bot: Bot, user_chat_id: int, text: str) -> None:
    """Send setup prompts, schedule alerts, or error notices strictly in private chat."""
    await bot.send_message(
        chat_id=user_chat_id,
        text=text,
        parse_mode=ParseMode.HTML,
    )


async def main() -> None:
    bot = Bot(token=BOT_TOKEN)

    signal_text = format_signal_message(
        pair="EUR/USD OTC",
        direction="CALL",
        entry_time="19:00",
    )
    result_text = format_result_message(
        pair="EUR/USD OTC",
        direction="CALL",
        is_win=True,
        accuracy="89.40%",
    )
    summary_text = format_performance_summary(
        total_signals=90,
        wins=71,
        losses=19,
        win_rate="78.89%",
    )

    await send_to_channel(bot, CHANNEL_ID, signal_text)
    await send_to_channel(bot, CHANNEL_ID, result_text)
    await send_to_channel(bot, CHANNEL_ID, summary_text)


if __name__ == "__main__":
    asyncio.run(main())
