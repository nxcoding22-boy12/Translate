import asyncio
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Document, InlineKeyboardButton, InlineKeyboardMarkup, Message

BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "123456789").split(",") if x.strip()}
MAX_FILE_BYTES = 50 * 1024 * 1024

router = Router()


@dataclass
class UserProfile:
    user_id: int
    approved: bool = False
    expires_at: datetime | None = None
    target_lang: str = "hi"
    output_format: str = "docx"
    split_mode: str = "auto"  # auto | none | 500kb | 1mb | 2mb


@dataclass
class Job:
    job_id: int
    user_id: int
    file_name: str
    file_size: int
    target_lang: str
    output_format: str
    split_size: str
    status: str = "Queued"


users_db: Dict[int, UserProfile] = {}
pending_requests: set[int] = set()
job_queue: List[Job] = []
job_counter = 0


def get_user(user_id: int) -> UserProfile:
    if user_id not in users_db:
        users_db[user_id] = UserProfile(user_id=user_id, approved=(user_id in ADMIN_IDS))
    return users_db[user_id]


def has_active_access(user: UserProfile) -> bool:
    if user.user_id in ADMIN_IDS:
        return True
    if not user.approved:
        return False
    if user.expires_at and datetime.now(timezone.utc) >= user.expires_at:
        user.approved = False
        return False
    return True


def resolve_split_size(file_size_bytes: int, split_mode: str) -> str:
    if split_mode != "auto":
        return split_mode
    mb = file_size_bytes / (1024 * 1024)
    if mb < 1:
        return "none"
    if mb <= 5:
        return "500kb"
    if mb <= 15:
        return "1mb"
    return "2mb"


def settings_keyboard(user: UserProfile) -> InlineKeyboardMarkup:
    langs = [("hi", "Hindi"), ("en", "English"), ("es", "Spanish")]
    formats = [("docx", "DOCX"), ("epub", "EPUB"), ("txt", "TXT")]
    splits = [("auto", "Auto"), ("none", "No Split"), ("500kb", "500 KB"), ("1mb", "1 MB"), ("2mb", "2 MB")]

    rows = [
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if user.target_lang == code else ''}{label}",
                callback_data=f"set:lang:{code}",
            )
            for code, label in langs
        ],
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if user.output_format == code else ''}{label}",
                callback_data=f"set:fmt:{code}",
            )
            for code, label in formats
        ],
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if user.split_mode == code else ''}{label}",
                callback_data=f"set:split:{code}",
            )
            for code, label in splits[:3]
        ],
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if user.split_mode == code else ''}{label}",
                callback_data=f"set:split:{code}",
            )
            for code, label in splits[3:]
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    user = get_user(message.from_user.id)
    status = "Active" if has_active_access(user) else "Locked"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Settings", callback_data="open:settings")],
            [InlineKeyboardButton(text="Request Access", callback_data="req:access")],
        ]
    )
    await message.answer(
        f"**Nx Translate** mein swagat hai!\n\n"
        f"Access Status: **{status}**\n"
        f"Supported files: `DOCX`, `EPUB`, `PDF`, `TXT` (max 50 MB)\n"
        f"Split mode: **{user.split_mode.upper()}** (automatic size detection supported)\n\n"
        f"File bhejiye ya `/settings` use kijiye.",
        parse_mode="Markdown",
        reply_markup=kb,
    )


@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    await message.answer(f"Aapki Telegram ID: `{message.from_user.id}`", parse_mode="Markdown")


@router.message(Command("access"))
async def cmd_access(message: Message) -> None:
    user = get_user(message.from_user.id)
    if has_active_access(user):
        await message.answer("Aapke paas pehle se active access hai. `/myaccess` check karein.")
        return
    pending_requests.add(user.user_id)
    for admin_id in ADMIN_IDS:
        try:
            await message.bot.send_message(
                admin_id,
                f"Access request from `{user.user_id}` (@{message.from_user.username or 'no_username'})\n"
                f"Approve karne ke liye: `/approve {user.user_id} 1d`",
                parse_mode="Markdown",
            )
        except Exception:
            pass
    await message.answer("Access request admin ko bhej di gayi hai.")


@router.callback_query(F.data == "req:access")
async def cb_req_access(callback: CallbackQuery) -> None:
    await cmd_access(callback.message)
    await callback.answer()


@router.message(Command("myaccess"))
async def cmd_myaccess(message: Message) -> None:
    user = get_user(message.from_user.id)
    if not has_active_access(user):
        await message.answer("Access active nahi hai. Request ke liye `/access` bhejein.")
        return
    exp = user.expires_at.strftime("%Y-%m-%d %H:%M UTC") if user.expires_at else "Permanent / Admin"
    await message.answer(f"Plan: **Active**\nValidity: **{exp}**", parse_mode="Markdown")


@router.message(Command("settings"))
async def cmd_settings(message: Message) -> None:
    user = get_user(message.from_user.id)
    await message.answer(
        f"**Translation Settings**\n"
        f"Language: `{user.target_lang}` | Format: `{user.output_format.upper()}` | Split: `{user.split_mode.upper()}`",
        parse_mode="Markdown",
        reply_markup=settings_keyboard(user),
    )


@router.callback_query(F.data == "open:settings")
async def cb_open_settings(callback: CallbackQuery) -> None:
    user = get_user(callback.from_user.id)
    await callback.message.answer(
        f"**Translation Settings**\n"
        f"Language: `{user.target_lang}` | Format: `{user.output_format.upper()}` | Split: `{user.split_mode.upper()}`",
        parse_mode="Markdown",
        reply_markup=settings_keyboard(user),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("set:"))
async def cb_set_option(callback: CallbackQuery) -> None:
    _, kind, value = callback.data.split(":")
    user = get_user(callback.from_user.id)
    if kind == "lang":
        user.target_lang = value
    elif kind == "fmt":
        user.output_format = value
    elif kind == "split":
        user.split_mode = value

    await callback.message.edit_text(
        f"**Translation Settings**\n"
        f"Language: `{user.target_lang}` | Format: `{user.output_format.upper()}` | Split: `{user.split_mode.upper()}`",
        parse_mode="Markdown",
        reply_markup=settings_keyboard(user),
    )
    await callback.answer("Saved")


@router.message(Command("approve"))
async def cmd_approve(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer("Usage: `/approve <user_id> [days]`", parse_mode="Markdown")
        return
    target_id = int(parts[1])
    days = int(parts[2].rstrip("d")) if len(parts) >= 3 else 1
    user = get_user(target_id)
    user.approved = True
    user.expires_at = datetime.now(timezone.utc) + timedelta(days=days)
    pending_requests.discard(target_id)
    await message.answer(f"User `{target_id}` approved for `{days}d`.", parse_mode="Markdown")


@router.message(Command("revoke"))
async def cmd_revoke(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer("Usage: `/revoke <user_id>`", parse_mode="Markdown")
        return
    target_id = int(parts[1])
    user = get_user(target_id)
    user.approved = False
    user.expires_at = None
    await message.answer(f"Access revoked for `{target_id}`.", parse_mode="Markdown")


@router.message(Command("status", "queue"))
async def cmd_status(message: Message) -> None:
    user_jobs = [j for j in job_queue if j.user_id == message.from_user.id]
    if not user_jobs:
        await message.answer("Aapki koi active ya queued job nahi hai.")
        return
    lines = []
    for idx, j in enumerate(job_queue, start=1):
        if j.user_id == message.from_user.id:
            lines.append(f"#{j.job_id} — `{j.file_name}` | Pos: `{idx}` | Split: `{j.split_size}` | {j.status}")
    await message.answer("\n".join(lines), parse_mode="Markdown")


@router.message(Command("cancel"))
async def cmd_cancel(message: Message) -> None:
    global job_queue
    before = len(job_queue)
    job_queue = [j for j in job_queue if j.user_id != message.from_user.id]
    removed = before - len(job_queue)
    await message.answer(f"{removed} job(s) cancelled." if removed else "Cancel karne ke liye koi job nahi mili.")


@router.message(F.document)
async def handle_document(message: Message) -> None:
    global job_counter
    user = get_user(message.from_user.id)
    if not has_active_access(user):
        await message.answer("File translate karne ke liye pehle `/access` se access lein.")
        return

    doc: Document = message.document
    file_name = doc.file_name or "document"
    ext = os.path.splitext(file_name)[1].lower()
    if ext not in {".docx", ".epub", ".pdf", ".txt"}:
        await message.answer("Sirf `DOCX`, `EPUB`, `PDF`, aur `TXT` files supported hain.", parse_mode="Markdown")
        return

    size = doc.file_size or 0
    if size > MAX_FILE_BYTES:
        await message.answer("File size 50 MB se zyada nahi hona chahiye.")
        return

    auto_split = resolve_split_size(size, user.split_mode)
    job_counter += 1
    job = Job(
        job_id=job_counter,
        user_id=user.user_id,
        file_name=file_name,
        file_size=size,
        target_lang=user.target_lang,
        output_format=user.output_format,
        split_size=auto_split,
    )
    job_queue.append(job)

    await message.answer(
        f"Job **#{job.job_id}** queue mein add ho gayi!\n"
        f"File: `{file_name}` ({round(size / (1024 * 1024), 2)} MB)\n"
        f"Target: `{user.target_lang}` | Format: `{user.output_format.upper()}`\n"
        f"Split Size: **`{auto_split.upper()}`** (Mode: `{user.split_mode}`)",
        parse_mode="Markdown",
    )


async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
  
