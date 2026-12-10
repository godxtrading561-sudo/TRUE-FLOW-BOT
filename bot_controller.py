import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

logger = logging.getLogger("bot_controller")

IST = ZoneInfo("Asia/Kolkata")
CONTROLLER_STATE_FILE = Path("controller_state.json")

ADMIN_USER_ID = int(
    (os.getenv("ADMIN_USER_ID") or os.getenv("ADMIN_ID") or "0").strip() or "0"
)
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "").lstrip("@").strip()

MAX_LIMITS = {
    "forex": 10,
    "future": 100,
    "auto": 300,
}

BOT_DISPLAY_NAMES = {
    "forex": "𝗙𝗢𝗥𝗘𝗫 𝗕𝗢𝗧",
    "future": "𝗙𝗨𝗧𝗨𝗥𝗘 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧",
    "auto": "𝗔𝗨𝗧𝗢 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧",
}

BOT_ORDER = ["forex", "future", "auto"]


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


def now_ist() -> datetime:
    return datetime.now(IST)


def today_str() -> str:
    return now_ist().strftime("%Y-%m-%d")


def load_controller_state() -> dict:
    default = {
        "buyers": {},
        "channels": {},
        "last_starter_id": None,
    }
    if not CONTROLLER_STATE_FILE.exists():
        return default
    try:
        data = json.loads(CONTROLLER_STATE_FILE.read_text(encoding="utf-8"))
        for k, v in default.items():
            data.setdefault(k, v)
        return data
    except Exception:
        return default


def save_controller_state(state: dict) -> None:
    tmp = CONTROLLER_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(CONTROLLER_STATE_FILE)


def can_send_signal(bot_type: str, channel_id: str) -> bool:
    cid = str(channel_id).strip()
    if not cid:
        return False
    now = now_ist()
    if now.hour >= 22 or now.hour < 6:
        return False

    state = load_controller_state()
    ch = state["channels"].get(cid)
    if not ch or not ch.get("active"):
        return False

    exp_iso = ch.get("expires_at")
    if exp_iso and now >= datetime.fromisoformat(exp_iso):
        return False

    if ch.get("setup_date") != today_str():
        return False

    limit = int(ch.get("daily_limit", 0))
    sent = int(ch.get("trades_today", 0))
    return limit > 0 and sent < limit


def record_trade_sent(channel_id: str) -> None:
    cid = str(channel_id).strip()
    state = load_controller_state()
    ch = state["channels"].get(cid)
    if not ch:
        return
    if ch.get("setup_date") != today_str():
        ch["trades_today"] = 0
        ch["wins_today"] = 0
        ch["losses_today"] = 0
    ch["trades_today"] = int(ch.get("trades_today", 0)) + 1
    save_controller_state(state)


def record_trade_result(channel_id: str, is_win: bool) -> None:
    cid = str(channel_id).strip()
    state = load_controller_state()
    ch = state["channels"].get(cid)
    if not ch:
        return
    if is_win:
        ch["wins_today"] = int(ch.get("wins_today", 0)) + 1
    else:
        ch["losses_today"] = int(ch.get("losses_today", 0)) + 1
    save_controller_state(state)


def _welcome_msg() -> str:
    return (
        f"💎 {b('WELCOME TO TRUE FLOW BOT CONTROLLER')} ⚡\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 {b('1. AUTO SIGNAL BOT')} ▸ {b('HIGH-ACCURACY OTC & LIVE 1M SIGNALS (UP TO 300/DAY)')}\n"
        f"🚀 {b('2. FUTURE SIGNAL BOT')} ▸ {b('ADVANCE SCHEDULED SIGNALS WITH EXACT ENTRY TIMING (UP TO 100/DAY)')}\n"
        f"💱 {b('3. FOREX SIGNAL BOT')} ▸ {b('REAL-TIME FOREX CHARTS WITH ENTRY, SL & 1:3 TP TRACKING (UP TO 10/DAY)')}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🛡️ {b('STATUS')} ▸ {b('WAITING FOR ADMIN CONTROLLER ACTIVATION')}\n"
        f"📝 {b('NOTE')} ▸ {b('ONCE ADMIN ACTIVATES YOUR CHANNEL, YOUR CONTROL PANEL WILL GO LIVE HERE AUTOMATICALLY')} ⚡"
    )


def _activated_msg(bot_type: str, channel_id: str, join_dt: datetime) -> str:
    join_str = b(join_dt.strftime("%d %b %Y").upper())
    return (
        "🏆 𝗖𝗢𝗡𝗚𝗥𝗔𝗧𝗨𝗟𝗔𝗧𝗜𝗢𝗡𝗦! 𝗖𝗢𝗡𝗧𝗥𝗢𝗟𝗟𝗘𝗥 𝗔𝗖𝗧𝗜𝗩𝗔𝗧𝗘𝗗 ⚡\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "🏆 𝗖𝗢𝗡𝗚𝗥𝗔𝗧𝗨𝗟𝗔𝗧𝗜𝗢𝗡𝗦! 𝗖𝗢𝗡𝗧𝗥𝗢𝗟𝗟𝗘𝗥 𝗔𝗖𝗧𝗜𝗩𝗔𝗧𝗘𝗗 ⚡\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📢 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 𝗧𝗬𝗣𝗘 ▸ {BOT_DISPLAY_NAMES[bot_type]}\n"
        f"🆔 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 𝗜𝗗 ▸ {b(str(channel_id))}\n"
        "🎛️ 𝗖𝗢𝗡𝗧𝗥𝗢𝗟𝗟𝗘𝗥 ▸ 𝗧𝗨𝗥𝗡𝗘𝗗 𝗢𝗡 𝗦𝗨𝗖𝗖𝗘𝗦𝗦𝗙𝗨𝗟𝗟𝗬 ✅\n"
        f"📅 𝗝𝗢𝗜𝗡𝗜𝗡𝗚 𝗗𝗔𝗧𝗘 ▸ {join_str}\n"
        "⏳ 𝗩𝗔𝗟𝗜𝗗𝗜𝗧𝗬 ▸ 𝟭 𝗠𝗢𝗡𝗧𝗛\n"
        "🛡️ 𝗦𝗘𝗖𝗨𝗥𝗜𝗧𝗬 ▸ 𝗦𝗬𝗡𝗖𝗘𝗗 & 𝗩𝗘𝗥𝗜𝗙𝗜𝗘𝗗\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📝 𝗡𝗢𝗧𝗘 ▸ 𝗖𝗢𝗡𝗧𝗥𝗢𝗟 𝗣𝗔𝗡𝗘𝗟 𝗜𝗦 𝗟𝗜𝗩𝗘. 𝗧𝗥𝗔𝗖𝗞 𝗦𝗘𝗧𝗨𝗣𝗦 & 𝗠𝗔𝗡𝗔𝗚𝗘 𝗦𝗘𝗦𝗦𝗜𝗢𝗡𝗦 𝗪𝗜𝗧𝗛 𝗙𝗨𝗟𝗟 𝗖𝗢𝗡𝗧𝗥𝗢𝗟 💎"
    )


def _deactivated_msg(bot_type: str, channel_id: str) -> str:
    return (
        "🛑 𝗕𝗢𝗧 𝗗𝗘𝗔𝗖𝗧𝗜𝗩𝗔𝗧𝗘𝗗 • 𝗔𝗖𝗖𝗘𝗦𝗦 𝗣𝗔𝗨𝗦𝗘𝗗 ⚠️\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "🤖 𝗦𝗬𝗦𝗧𝗘𝗠 ▸ 𝗧𝗥𝗨𝗘 𝗙𝗟𝗢𝗪 𝗕𝗢𝗧\n"
        f"📢 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 𝗧𝗬𝗣𝗘 ▸ {BOT_DISPLAY_NAMES[bot_type]}\n"
        f"🆔 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 𝗜𝗗 ▸ {b(str(channel_id))}\n"
        "🔴 𝗦𝗧𝗔𝗧𝗨𝗦 ▸ 𝗗𝗘𝗔𝗖𝗧𝗜𝗩𝗔𝗧𝗘𝗗\n"
        "📞 𝗢𝗣𝗧𝗜𝗢𝗡 ▸ 𝗖𝗢𝗡𝗧𝗔𝗖𝗧 𝗨𝗦\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📝 𝗡𝗢𝗧𝗘 ▸ 𝗬𝗢𝗨𝗥 𝗕𝗢𝗧 𝗜𝗦 𝗗𝗘𝗔𝗖𝗧𝗜𝗩𝗔𝗧𝗘𝗗. 𝗣𝗟𝗘𝗔𝗦𝗘 𝗠𝗘𝗦𝗦𝗔𝗚𝗘 𝗧𝗛𝗘 𝗔𝗗𝗠𝗜𝗡 𝗧𝗢 𝗥𝗘𝗔𝗖𝗧𝗜𝗩𝗔𝗧𝗘 𝗜𝗧 ⚡"
    )


def _contact_us_markup() -> InlineKeyboardMarkup | None:
    if not ADMIN_USERNAME:
        return None
    prefill = quote("⚜️Activate my bot again ⚜️")
    url = f"https://t.me/{ADMIN_USERNAME}?text={prefill}"
    return InlineKeyboardMarkup([[InlineKeyboardButton("📞 CONTACT US", url=url)]])


def _setup_prompt_msg(bot_type: str, is_next: bool = False) -> str:
    header = "🛠️ 𝗦𝗘𝗧 𝗨𝗣 𝗬𝗢𝗨𝗥 𝗡𝗘𝗫𝗧\n 𝗕𝗢𝗧" if is_next else "🛠️ 𝗦𝗘𝗧 𝗨𝗣 𝗬𝗢𝗨𝗥 𝗕𝗢𝗧"
    if bot_type == "forex":
        line = "💱 𝗙𝗢𝗥𝗘𝗫 𝗕𝗢𝗧 ▸ 𝟭𝟬 𝗠𝗔𝗫𝗜𝗠𝗨𝗠 𝗣𝗘𝗥 𝗗𝗔𝗬"
    elif bot_type == "future":
        line = "🚀 𝗙𝗨𝗧𝗨𝗥𝗘 𝗕𝗢𝗧 ▸ 𝟭𝟬𝟬\n 𝗠𝗔𝗫𝗜𝗠𝗨𝗠 𝗣𝗘𝗥 𝗗𝗔𝗬"
    else:
        line = "🤖 𝗔𝗨𝗧𝗢 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧 ▸ 𝟯𝟬𝟬\n 𝗠𝗔𝗫𝗜𝗠𝗨𝗠 𝗣𝗘𝗥 𝗗𝗔𝗬"

    return (
        f"{header}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "❓ 𝗢𝗣𝗧𝗜𝗢𝗡 ▸ 𝗛𝗢𝗪 𝗠𝗔𝗡𝗬 𝗦𝗜𝗚𝗡𝗔𝗟𝗦 𝗗𝗢𝗘𝗦 𝗧𝗛𝗘 𝗕𝗢𝗧 𝗚𝗜𝗩𝗘 𝗜𝗡 𝗧𝗛𝗘 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 𝗧𝗢𝗗𝗔𝗬?\n\n"
        f"{line}"
    )


def _setup_success_msg(configured_types: list[str]) -> str:
    if len(configured_types) == 1:
        title_line = "𝗖𝗢𝗡𝗚𝗥𝗔𝗧𝗨𝗟𝗔𝗧𝗜𝗢𝗡𝗦! 𝗬𝗢𝗨𝗥 𝗧𝗥𝗨𝗘 𝗙𝗟𝗢𝗪 𝗕𝗢𝗧 🤖 𝗛𝗔𝗦 𝗕𝗘𝗘𝗡 𝗦𝗘𝗧 𝗨𝗣 𝗦𝗨𝗖𝗖𝗘𝗦𝗦𝗙𝗨𝗟𝗟𝗬."
    elif len(configured_types) == 2:
        title_line = "𝗖𝗢𝗡𝗚𝗥𝗔𝗧𝗨𝗟𝗔𝗧𝗜𝗢𝗡𝗦! 𝗬𝗢𝗨𝗥 𝗙𝗨𝗧𝗨𝗥𝗘 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧 / 𝗙𝗢𝗥𝗘𝗫 𝗕𝗢𝗧 🤖 𝗛𝗔𝗦 𝗕𝗘𝗘𝗡 𝗦𝗘𝗧 𝗨𝗣 𝗦𝗨𝗖𝗖𝗘𝗦𝗦𝗙𝗨𝗟𝗟𝗬."
    else:
        title_line = "𝗖𝗢𝗡𝗚𝗥𝗔𝗧𝗨𝗟𝗔𝗧𝗜𝗢𝗡𝗦! 𝗬𝗢𝗨𝗥 𝗙𝗨𝗧𝗨𝗥𝗘 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧 / 𝗙𝗢𝗥𝗘𝗫 𝗕𝗢𝗧 / 𝗔𝗨𝗧𝗢 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧 🤖 𝗛𝗔𝗦 𝗕𝗘𝗘𝗡 𝗦𝗘𝗧 𝗨𝗣 𝗦𝗨𝗖𝗖𝗘𝗦𝗦𝗙𝗨𝗟𝗟𝗬."

    return (
        "💐 𝗕𝗢𝗧 𝗦𝗘𝗧 𝗨𝗣 𝗦𝗨𝗖𝗖𝗘𝗦𝗦𝗙𝗨𝗟𝗟𝗬 ✅\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{title_line}\n\n"
        "𝗔𝗟𝗟 𝗬𝗢𝗨𝗥 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 𝗦𝗘𝗧𝗧𝗜𝗡𝗚𝗦, 𝗧𝗥𝗔𝗗𝗘 𝗟𝗜𝗠𝗜𝗧𝗦, 𝗔𝗡𝗗 𝗦𝗜𝗚𝗡𝗔𝗟 𝗣𝗔𝗥𝗔𝗠𝗘𝗧𝗘𝗥𝗦 ⚙️ 𝗔𝗥𝗘 𝗡𝗢𝗪 𝗦𝗔𝗩𝗘𝗗 𝗔𝗡𝗗 𝗦𝗬𝗡𝗖𝗘𝗗.\n\n"
        "𝗧𝗛𝗘 𝗖𝗢𝗡𝗧𝗥𝗢𝗟𝗟𝗘𝗥 𝗜𝗦 𝗟𝗜𝗩𝗘 🟢, 𝗔𝗖𝗧𝗜𝗩𝗘, 𝗔𝗡𝗗 𝗥𝗘𝗔𝗗𝗬 𝗧𝗢 𝗗𝗘𝗟𝗜𝗩𝗘𝗥 𝗔𝗖𝗖𝗨𝗥𝗔𝗧𝗘 𝗦𝗜𝗚𝗡𝗔𝗟𝗦 𝗜𝗡 𝗬𝗢𝗨𝗥 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 🚀\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )


def _all_limits_summary_msg(limits_by_type: dict[str, int]) -> str:
    auto_v = b(str(limits_by_type["auto"])) if "auto" in limits_by_type else b("NOT ACTIVE")
    fut_v = b(str(limits_by_type["future"])) if "future" in limits_by_type else b("NOT ACTIVE")
    fx_v = b(str(limits_by_type["forex"])) if "forex" in limits_by_type else b("NOT ACTIVE")
    return (
        f"🤖 𝗔𝗨𝗧𝗢 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧 𝗧𝗥𝗔𝗗𝗘 𝗟𝗜𝗠𝗜𝗧 : {auto_v}\n\n"
        f"🚀 𝗙𝗨𝗧𝗨𝗥𝗘 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧 : {fut_v}\n\n"
        f"💱 𝗙𝗢𝗥𝗘𝗫 𝗦𝗜𝗚𝗡𝗔𝗟 𝗕𝗢𝗧 : {fx_v}"
    )


def _daily_summary_msg(total: int, won: int, lost: int) -> str:
    return (
        f"📈 𝗧𝗢𝗧𝗔𝗟 𝗧𝗥𝗔𝗗𝗘𝗦: {b(f'{total:02d}')}\n"
        f"🟩 𝗪𝗢𝗡: {b(f'{won:02d}')}\n"
        f"🟥 𝗟𝗢𝗦𝗧: {b(f'{lost:02d}')}\n\n"
        "💎 𝗣𝗢𝗪𝗘𝗥𝗘𝗗 𝗕𝗬 𝗧𝗥𝗨𝗘 𝗙𝗟𝗢𝗪 • 𝗖𝗢𝗥𝗘 💎"
    )


def _normalize_digits(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if 0x1D7EC <= code <= 0x1D7F5:
            out.append(str(code - 0x1D7EC))
        else:
            out.append(ch)
    return "".join(out)


def _parse_admin_activation(raw_text: str):
    norm = _normalize_digits(raw_text).upper()
    if "CHANNEL TYPE" not in norm or "CHANNEL ID" not in norm or "ONLINE" not in norm:
        return None

    if "FOREX" in norm:
        btype = "forex"
    elif "FUTURE" in norm:
        btype = "future"
    elif "AUTO" in norm:
        btype = "auto"
    else:
        return None

    m = re.search(r"(-100\d{5,}|-\d{5,})", norm)
    if not m:
        return None
    return btype, m.group(1)


async def _detect_channel_owner(bot: Bot, channel_id: str, fallback_id: int | None) -> int | None:
    try:
        admins = await bot.get_chat_administrators(chat_id=int(channel_id))
        for adm in admins:
            if adm.status == "creator" and not adm.user.is_bot:
                return adm.user.id
        for adm in admins:
            if not adm.user.is_bot and adm.user.id != ADMIN_USER_ID:
                return adm.user.id
    except Exception as exc:
        logger.warning("[controller] Could not inspect admins of %s: %s", channel_id, exc)
    return fallback_id


def _owner_active_types(state: dict, owner_id: int) -> list[str]:
    found = set()
    for info in state["channels"].values():
        if info.get("owner_id") == owner_id and info.get("active"):
            found.add(info["bot_type"])
    return [t for t in BOT_ORDER if t in found]


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or not update.message:
        return
    state = load_controller_state()
    uid_str = str(user.id)
    buyer = state["buyers"].setdefault(uid_str, {
        "username": user.username or "",
        "name": user.full_name or "",
        "pending_setup_queue": [],
        "current_setup_bot": None,
    })
    buyer["username"] = user.username or buyer.get("username", "")
    buyer["name"] = user.full_name or buyer.get("name", "")
    if user.id != ADMIN_USER_ID:
        state["last_starter_id"] = user.id
    save_controller_state(state)

    await update.message.reply_text(_welcome_msg())


async def handle_dm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    msg = update.message
    if not user or not msg or not msg.text:
        return

    text = msg.text.strip()
    state = load_controller_state()

    if ADMIN_USER_ID and user.id == ADMIN_USER_ID:
        parsed = _parse_admin_activation(text)
        if parsed:
            btype, cid = parsed
            owner_id = await _detect_channel_owner(context.bot, cid, state.get("last_starter_id"))
            if not owner_id:
                await msg.reply_text("⚠️ Buyer ID detect nahi hui. Pehle buyer ko bot mein /start bhejne ko bolo ya bot ko channel mein admin banao.")
                return

            join_dt = now_ist()
            exp_dt = join_dt + timedelta(days=30)

            state["channels"][cid] = {
                "bot_type": btype,
                "owner_id": owner_id,
                "active": True,
                "joined_at": join_dt.isoformat(),
                "expires_at": exp_dt.isoformat(),
                "daily_limit": 0,
                "setup_date": "",
                "trades_today": 0,
                "wins_today": 0,
                "losses_today": 0,
                "summary_sent_date": "",
            }

            owner_types = _owner_active_types(state, owner_id)
            buyer_rec = state["buyers"].setdefault(str(owner_id), {
                "username": "",
                "name": "",
                "pending_setup_queue": [],
                "current_setup_bot": None,
            })
            buyer_rec["pending_setup_queue"] = list(owner_types)
            first_bot = buyer_rec["pending_setup_queue"].pop(0)
            buyer_rec["current_setup_bot"] = first_bot
            save_controller_state(state)

            await context.bot.send_message(chat_id=owner_id, text=_activated_msg(btype, cid, join_dt))
            await context.bot.send_message(chat_id=owner_id, text=_setup_prompt_msg(first_bot, is_next=False))
            await msg.reply_text(f"✅ Activated {btype.upper()} ({cid}) for Buyer ID {owner_id} (Total active bots: {len(owner_types)})")
            return

    uid_str = str(user.id)
    buyer = state["buyers"].get(uid_str)
    if not buyer or not buyer.get("current_setup_bot"):
        return

    norm_num = _normalize_digits(text).strip()
    if not norm_num.isdigit():
        curr = buyer["current_setup_bot"]
        await msg.reply_text(f"⚠️ Please enter a valid number (1 to {MAX_LIMITS[curr]}).")
        return

    val = int(norm_num)
    curr_bot = buyer["current_setup_bot"]
    max_allowed = MAX_LIMITS[curr_bot]
    if val < 1 or val > max_allowed:
        await msg.reply_text(f"⚠️ Maximum allowed for {curr_bot.upper()} BOT is {max_allowed}. Please enter between 1 and {max_allowed}.")
        return

    for cid, ch in state["channels"].items():
        if ch.get("owner_id") == user.id and ch.get("active") and ch.get("bot_type") == curr_bot:
            ch["daily_limit"] = val
            ch["setup_date"] = today_str()
            ch["trades_today"] = 0
            ch["wins_today"] = 0
            ch["losses_today"] = 0

    owner_types = _owner_active_types(state, user.id)
    done_idx = owner_types.index(curr_bot) if curr_bot in owner_types else 0
    configured_so_far = owner_types[: done_idx + 1]

    await msg.reply_text(_setup_success_msg(configured_so_far))

    queue = buyer.get("pending_setup_queue") or []
    if queue:
        next_bot = queue.pop(0)
        buyer["pending_setup_queue"] = queue
        buyer["current_setup_bot"] = next_bot
        save_controller_state(state)
        await msg.reply_text(_setup_prompt_msg(next_bot, is_next=True))
    else:
        buyer["current_setup_bot"] = None
        save_controller_state(state)
        if len(owner_types) >= 2:
            limits_map = {}
            for ch in state["channels"].values():
                if ch.get("owner_id") == user.id and ch.get("active"):
                    limits_map[ch["bot_type"]] = int(ch.get("daily_limit", 0))
            await msg.reply_text(_all_limits_summary_msg(limits_map))


async def controller_housekeeping_loop(bot: Bot) -> None:
    last_morning_prompt_date = ""
    while True:
        try:
            now = now_ist()
            t_str = today_str()
            state = load_controller_state()
            changed = False

            for cid, ch in state["channels"].items():
                if not ch.get("active"):
                    continue
                exp_iso = ch.get("expires_at")
                if exp_iso and now >= datetime.fromisoformat(exp_iso):
                    ch["active"] = False
                    changed = True
                    owner_id = ch.get("owner_id")
                    if owner_id:
                        try:
                            await bot.send_message(
                                chat_id=owner_id,
                                text=_deactivated_msg(ch["bot_type"], cid),
                                reply_markup=_contact_us_markup(),
                            )
                        except Exception as exc:
                            logger.warning("[controller] Deactivation DM failed: %s", exc)

            if now.hour == 22 and now.minute < 5:
                for cid, ch in state["channels"].items():
                    if not ch.get("active"):
                        continue
                    if ch.get("summary_sent_date") == t_str:
                        continue
                    total = int(ch.get("trades_today", 0))
                    won = int(ch.get("wins_today", 0))
                    lost = int(ch.get("losses_today", 0))
                    ch["summary_sent_date"] = t_str
                    changed = True
                    summary_txt = _daily_summary_msg(total, won, lost)
                    try:
                        await bot.send_message(chat_id=int(cid), text=summary_txt)
                    except Exception:
                        pass
                    if ch.get("owner_id"):
                        try:
                            await bot.send_message(chat_id=ch["owner_id"], text=summary_txt)
                        except Exception:
                            pass

            if 6 <= now.hour < 22 and last_morning_prompt_date != t_str:
                last_morning_prompt_date = t_str
                owners_needing_setup: dict[int, list[str]] = {}
                for cid, ch in state["channels"].items():
                    if ch.get("active") and ch.get("setup_date") != t_str and ch.get("owner_id"):
                        oid = int(ch["owner_id"])
                        owners_needing_setup.setdefault(oid, [])
                        if ch["bot_type"] not in owners_needing_setup[oid]:
                            owners_needing_setup[oid].append(ch["bot_type"])

                for oid, btypes in owners_needing_setup.items():
                    ordered = [t for t in BOT_ORDER if t in btypes]
                    if not ordered:
                        continue
                    buyer_rec = state["buyers"].setdefault(str(oid), {
                        "username": "",
                        "name": "",
                        "pending_setup_queue": [],
                        "current_setup_bot": None,
                    })
                    buyer_rec["pending_setup_queue"] = ordered[1:]
                    buyer_rec["current_setup_bot"] = ordered[0]
                    changed = True
                    try:
                        await bot.send_message(chat_id=oid, text=_setup_prompt_msg(ordered[0], is_next=False))
                    except Exception as exc:
                        logger.warning("[controller] Morning setup DM failed for %s: %s", oid, exc)

            if changed:
                save_controller_state(state)
        except Exception as exc:
            logger.exception("[controller] Housekeeping error: %s", exc)

        await asyncio.sleep(30)


async def run_controller(token: str) -> None:
    if not token:
        logger.error("[controller] BOT_TOKEN missing")
        return
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler(["start", "startbot"], cmd_start))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, handle_dm))

    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)
    logger.info("[controller] Bot Controller polling started")
    try:
        await controller_housekeeping_loop(app.bot)
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        :
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        
