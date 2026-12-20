import asyncio
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import List

from openai import OpenAI
from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN") or "").strip()
OPENAI_API_KEY = (os.getenv("OPENAI_API_KEY") or "").strip()
DEFAULT_LANG = os.getenv("DEFAULT_TARGET_LANG", "Hindi").strip() or "Hindi"
MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", str(15 * 1024 * 1024)))  # 15 MB

if not BOT_TOKEN:
    print("ERROR: TELEGRAM_BOT_TOKEN set nahi hai. Railway Variables mein add karein.", file=sys.stderr)
    sys.exit(1)

if not OPENAI_API_KEY:
    print("ERROR: OPENAI_API_KEY set nahi hai. Railway Variables mein add karein.", file=sys.stderr)
    sys.exit(1)

SUPPORTED_EXTS = {".txt", ".md", ".srt", ".vtt", ".csv", ".json", ".html", ".log"}

client = OpenAI(api_key=OPENAI_API_KEY)
QUEUE_SEMAPHORE = asyncio.Semaphore(2)


def split_text_chunks(text: str, max_chars: int = 3500) -> List[str]:
    """Text ko lines/blocks ke hisaab se chunks mein baantta hai."""
    blocks = re.split(r"(\n\s*\n)", text)
    chunks: List[str] = []
    current = ""

    for block in blocks:
        if not block:
            continue
        if len(current) + len(block) <= max_chars:
            current += block
        else:
            if current.strip():
                chunks.append(current)
            if len(block) <= max_chars:
                current = block
            else:
                for i in range(0, len(block), max_chars):
                    chunks.append(block[i : i + max_chars])
                current = ""

    if current.strip():
        chunks.append(current)
    return chunks


def strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned)
    return cleaned


def translate_chunk_sync(chunk: str, target_lang: str, ext: str) -> str:
    extra_rule = ""
    if ext in {".srt", ".vtt"}:
        extra_rule = "Keep all timestamps, sequence numbers, and cue formatting exact. Translate only spoken/caption text."
    elif ext == ".json":
        extra_rule = "Preserve valid JSON structure and keys; translate only human-readable string values."
    elif ext in {".csv", ".html", ".md"}:
        extra_rule = f"Preserve {ext} structure, tags, delimiters, and markdown syntax."

    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        temperature=0.2,
        messages=[
            {
                "role": "system",
                "content": (
                    f"You are a precise file translator. Translate the input into natural {target_lang}. "
                    f"Do not add commentary, notes, or markdown fences around the output. {extra_rule}"
                ),
            },
            {"role": "user", "content": chunk},
        ],
    )
    content = resp.choices[0].message.content or ""
    return strip_code_fences(content)


def parse_target_lang(caption: str | None, user_id: int, user_langs: dict) -> str:
    if caption:
        cleaned = caption.strip()
        if cleaned.startswith("/"):
            cleaned = cleaned[1:].strip()
        if cleaned:
            return cleaned
    return user_langs.get(user_id, DEFAULT_LANG)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    await update.message.reply_text(
        "File Translate Bot ready hai!\n\n"
        "• Koi bhi text/subtitle/data file (.txt, .md, .srt, .vtt, .csv, .json, .html, .log) bhejein.\n"
        "• Caption mein target language likh sakte hain (e.g. `Spanish`, `English`, `Hinglish`).\n"
        "• Default language badalne ke liye: `/lang Hindi`"
    )


async def lang_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    user_langs = context.bot_data.setdefault("user_langs", {})
    if not context.args:
        current = user_langs.get(update.effective_user.id, DEFAULT_LANG)
        await update.message.reply_text(f"Current language: {current}\nUsage: /lang Marathi")
        return
    lang = " ".join(context.args).strip()
    user_langs[update.effective_user.id] = lang
    await update.message.reply_text(f"Default target language set to: {lang}")


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    doc = msg.document if msg else None
    if not msg or not doc or not update.effective_user:
        return

    filename = doc.file_name or "file.txt"
    ext = Path(filename).suffix.lower()

    if ext not in SUPPORTED_EXTS:
        await msg.reply_text(
            f"Unsupported file type (`{ext or 'none'}`).\n"
            f"Supported: {', '.join(sorted(SUPPORTED_EXTS))}"
        )
        return

    if doc.file_size and doc.file_size > MAX_FILE_BYTES:
        await msg.reply_text("File size limit se bada hai (max 15 MB).")
        return

    user_langs = context.bot_data.setdefault("user_langs", {})
    target_lang = parse_target_lang(msg.caption, update.effective_user.id, user_langs)
    status = await msg.reply_text(f"`{filename}` → **{target_lang}** translate ho raha hai...", parse_mode="Markdown")

    async with QUEUE_SEMAPHORE:
        with tempfile.TemporaryDirectory() as tmp:
            in_path = Path(tmp) / f"input{ext}"
            out_name = f"{Path(filename).stem}_{target_lang.lower().replace(' ', '_')}{ext}"
            out_path = Path(tmp) / out_name

            tg_file = await doc.get_file()
            await tg_file.download_to_drive(str(in_path))

            try:
                raw_text = in_path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                raw_text = in_path.read_text(encoding="latin-1")

            chunks = split_text_chunks(raw_text)
            translated_chunks: List[str] = []

            for idx, chunk in enumerate(chunks, start=1):
                if len(chunks) > 1 and idx % 2 == 1:
                    try:
                        await status.edit_text(f"Translating chunk {idx}/{len(chunks)}...")
                    except Exception:
                        pass
                part = await asyncio.to_thread(translate_chunk_sync, chunk, target_lang, ext)
                translated_chunks.append(part)

            final_text = "\n\n".join(translated_chunks)
            out_path.write_text(final_text, encoding="utf-8")

            with out_path.open("rb") as f_out:
                await msg.reply_document(
                    document=f_out,
                    filename=out_name,
                    caption=f"Translated to {target_lang}",
                )

            try:
                await status.delete()
            except Exception:
                pass


def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("lang", lang_cmd))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
    
