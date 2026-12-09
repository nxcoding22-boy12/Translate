import asyncio
import os
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Document, InlineKeyboardButton, InlineKeyboardMarkup, Message

from db import ensure_user, get_all_users, has_active_access, set_user_access, set_user_setting
from queue_runner import JobQueueManager

BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
MAX_FILE_BYTES = 50 * 1024 * 1024

router = Router()
queue_manager = JobQueueManager()
pending_requests: set[int] = set()


def settings_keyboard(user: dict) -> InlineKeyboardMarkup:
    langs = [("hi", "Hindi"), ("en", "English"), ("es", "Spanish")]
    formats = [("docx", "DOCX"), ("epub", "EPUB"), ("txt", "TXT")]
    splits = [("auto", "Auto"), ("none", "No Split"), ("500kb", "500 KB"), ("1mb", "1 MB"), ("2mb", "2 MB")]

    rows = [
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if user['target_lang'] == code else ''}{label}",
                callback_data=f"set:lang:{code}",
            )
            for code, label in langs
        ],
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if user['output_format'] == code else ''}{label}",
                callback_data=f"set:fmt:{code}",
            )
            for code, label in formats
        ],
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if user['split_mode'] == code else ''}{label}",
                callback_data=f"set:split:{code}",
            )
            for code, label in splits[:3]
        ],
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if user['split_mode'] == code else ''}{label}",
                callback_data=f"set:split:{code}",
            )
            for code, label in splits[3:]
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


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


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    uid = message.from_user.id
    user = ensure_user(uid, is_admin=(uid in ADMIN_IDS))
    active = has_active_access(user, ADMIN_IDS)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Settings", callback_data="open:settings")],
            [InlineKeyboardButton(text="Request Access", callback_data="req:access")],
        ]
    )
    await message.answer(
        f"**Nx Translate** ready hai!\n"
        f"Status: **{'Active' if active else 'Locked'}**\n"
        f"Split Mode: **{user['split_mode'].upper()}** (Auto size detection on)\n"
        f"Supported: `DOCX`, `EPUB`, `PDF`, `TXT` (max 50 MB)\n\n"
        f"Commands: `/settings`, `/myaccess`, `/status`, `/cancel`, `/id`, `/help`",
        parse_mode="Markdown",
        reply_markup=kb,
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "**Nx Translate Guide**\n"
        "1. `/access` se access request karein.\n"
        "2. `/settings` se Language, Output Format, aur Split Mode set karein.\n"
        "3. `DOCX`, `EPUB`, `PDF`, ya `TXT` file bhejein (max 50 MB).\n"
        "4. `/status` se queue check karein ya `/cancel` se job cancel karein.",
        parse_mode="Markdown",
    )


@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    await message.answer(f"Aapki ID: `{message.from_user.id}`", parse_mode="Markdown")


@router.message(Command("access"))
async def cmd_access(message: Message) -> None:
    uid = message.from_user.id
    user = ensure_user(uid, is_admin=(uid in ADMIN_IDS))
    if has_active_access(user, ADMIN_IDS):
        await message.answer("Aapka access pehle se active hai.")
        return
    pending_requests.add(uid)
    for admin_id in ADMIN_IDS:
        try:
            await message.bot.send_message(
                admin_id,
                f"Access request: `{uid}` (@{message.from_user.username or 'none'})\nApprove: `/approve {uid} 1d`",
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
    uid = message.from_user.id
    user = ensure_user(uid, is_admin=(uid in ADMIN_IDS))
    if not has_active_access(user, ADMIN_IDS):
        await message.answer("Access active nahi hai. `/access` bhejein.")
        return
    exp = user["expires_at"] or "Permanent / Admin"
    await message.answer(f"Plan: **Active**\nValidity: **{exp}**", parse_mode="Markdown")


@router.message(Command("settings"))
async def cmd_settings(message: Message) -> None:
    uid = message.from_user.id
    user = ensure_user(uid, is_admin=(uid in ADMIN_IDS))
    await message.answer(
        f"**Settings**\nLang: `{user['target_lang']}` | Format: `{user['output_format'].upper()}` | Split: `{user['split_mode'].upper()}`",
        parse_mode="Markdown",
        reply_markup=settings_keyboard(user),
    )


@router.callback_query(F.data == "open:settings")
async def cb_open_settings(callback: CallbackQuery) -> None:
    await cmd_settings(callback.message)
    await callback.answer()


@router.callback_query(F.data.startswith("set:"))
async def cb_set_option(callback: CallbackQuery) -> None:
    _, kind, value = callback.data.split(":")
    uid = callback.from_user.id
    ensure_user(uid, is_admin=(uid in ADMIN_IDS))
    col_map = {"lang": "target_lang", "fmt": "output_format", "split": "split_mode"}
    set_user_setting(uid, col_map[kind], value)
    user = ensure_user(uid, is_admin=(uid in ADMIN_IDS))
    await callback.message.edit_text(
        f"**Settings**\nLang: `{user['target_lang']}` | Format: `{user['output_format'].upper()}` | Split: `{user['split_mode'].upper()}`",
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
    ensure_user(target_id, is_admin=(target_id in ADMIN_IDS))
    exp_iso = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
    set_user_access(target_id, True, exp_iso)
    pending_requests.discard(target_id)
    await message.answer(f"Approved `{target_id}` for `{days}d`.", parse_mode="Markdown")


@router.message(Command("revoke"))
async def cmd_revoke(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer("Usage: `/revoke <user_id>`", parse_mode="Markdown")
        return
    target_id = int(parts[1])
    ensure_user(target_id, is_admin=(target_id in ADMIN_IDS))
    set_user_access(target_id, False, None)
    await message.answer(f"Revoked `{target_id}`.", parse_mode="Markdown")


@router.message(Command("users"))
async def cmd_users(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        return
    users = get_all_users()
    if not users:
        await message.answer("Koi user registered nahi hai.")
        return
    lines = [
        f"`{u['user_id']}` | {'Active' if u['approved'] else 'Locked'} | {u['expires_at'] or 'No expiry'}"
        for u in users[:50]
    ]
    await message.answer("\n".join(lines), parse_mode="Markdown")


@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        return
    text = (message.text or "").partition(" ")[2].strip()
    if not text:
        await message.answer("Usage: `/broadcast <message>`", parse_mode="Markdown")
        return
    sent = 0
    for u in get_all_users():
        if u["approved"]:
            try:
                await message.bot.send_message(u["user_id"], text)
                sent += 1
            except Exception:
                pass
    await message.answer(f"Broadcast sent to {sent} active user(s).")


@router.message(Command("status", "queue"))
async def cmd_status(message: Message) -> None:
    uid = message.from_user.id
    lines = [
        f"#{j.job_id} — `{j.file_name}` | Pos: `{idx}` | Split: `{j.split_size}` | {j.status}"
        for idx, j in enumerate(queue_manager.jobs, start=1)
        if j.user_id == uid
    ]
    await message.answer("\n".join(lines) if lines else "Koi active/queued job nahi hai.", parse_mode="Markdown")


@router.message(Command("cancel"))
async def cmd_cancel(message: Message) -> None:
    removed = queue_manager.cancel_user_jobs(message.from_user.id)
    await message.answer(f"{removed} job(s) cancelled." if removed else "Cancel karne ke liye koi job nahi mili.")


@router.message(F.document)
async def handle_document(message: Message) -> None:
    uid = message.from_user.id
    user = ensure_user(uid, is_admin=(uid in ADMIN_IDS))
    if not has_active_access(user, ADMIN_IDS):
        await message.answer("Pehle `/access` se access lein.")
        return

    doc: Document = message.document
    file_name = doc.file_name or "document"
    ext = os.path.splitext(file_name)[1].lower()
    if ext not in {".docx", ".epub", ".pdf", ".txt"}:
        await message.answer("Sirf `DOCX`, `EPUB`, `PDF`, aur `TXT` supported hain.", parse_mode="Markdown")
        return

    size = doc.file_size or 0
    if size > MAX_FILE_BYTES:
        await message.answer("File 50 MB se badi nahi honi chahiye.")
        return

    split_resolved = resolve_split_size(size, user["split_mode"])
    job = queue_manager.enqueue(
        user_id=uid,
        file_id=doc.file_id,
        file_name=file_name,
        file_size=size,
        target_lang=user["target_lang"],
        output_format=user["output_format"],
        split_size=split_resolved,
    )
    await message.answer(
        f"Job **#{job.job_id}** queued!\n"
        f"File: `{file_name}` | Split: **`{split_resolved.upper()}`** ({user['split_mode']})\n"
        f"Lang: `{user['target_lang']}` | Format: `{user['output_format'].upper()}`",
        parse_mode="Markdown",
    )


async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    worker_task = asyncio.create_task(queue_manager.run_loop(bot))
    try:
        await dp.start_polling(bot)
    finally:
        worker_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())

