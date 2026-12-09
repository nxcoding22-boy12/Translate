import asyncio
import tempfile
from pathlib import Path
from typing import Awaitable, Callable, List

from aiogram import Bot
from aiogram.types import FSInputFile
from docx import Document as DocxDocument
from ebooklib import epub
from pypdf import PdfReader

SPLIT_BYTES = {
    "500kb": 500 * 1024,
    "1mb": 1024 * 1024,
    "2mb": 2 * 1024 * 1024,
}


def extract_text_from_file(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext == ".txt":
        return file_path.read_text(encoding="utf-8", errors="ignore")
    if ext == ".docx":
        doc = DocxDocument(str(file_path))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    if ext == ".pdf":
        reader = PdfReader(str(file_path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if ext == ".epub":
        book = epub.read_epub(str(file_path))
        parts: List[str] = []
        for item in book.get_items():
            if item.get_type() == 9:  # ITEM_DOCUMENT
                raw = item.get_content().decode("utf-8", errors="ignore")
                clean = " ".join(
                    "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in raw).split()
                )
                if clean:
                    parts.append(clean)
        return "\n\n".join(parts)
    raise ValueError(f"Unsupported file extension: {ext}")


async def translate_text_chunk(text: str, target_lang: str) -> str:
    await asyncio.sleep(0.05)
    return f"[{target_lang.upper()}]\n{text}"


def split_translated_text(text: str, split_size: str) -> List[str]:
    limit = SPLIT_BYTES.get(split_size)
    if not limit:
        return [text]

    parts: List[str] = []
    current: List[str] = []
    current_bytes = 0

    for para in text.splitlines(keepends=True):
        p_bytes = len(para.encode("utf-8"))
        if current and current_bytes + p_bytes > limit:
            parts.append("".join(current))
            current = [para]
            current_bytes = p_bytes
        else:
            current.append(para)
            current_bytes += p_bytes

    if current:
        parts.append("".join(current))
    return parts or [text]


def write_output_file(
    content: str,
    out_format: str,
    out_path: Path,
    title: str,
    lang: str = "hi",
) -> Path:
    fmt = out_format.lower()
    if fmt == "txt":
        target = out_path.with_suffix(".txt")
        target.write_text(content, encoding="utf-8")
        return target

    if fmt == "docx":
        target = out_path.with_suffix(".docx")
        doc = DocxDocument()
        for line in content.splitlines():
            doc.add_paragraph(line)
        doc.save(str(target))
        return target

    if fmt == "epub":
        target = out_path.with_suffix(".epub")
        book = epub.EpubBook()
        book.set_title(title)
        book.set_language(lang)
        chapter = epub.EpubHtml(title=title, file_name="chap_01.xhtml", lang=lang)
        html_body = "".join(f"<p>{line}</p>" for line in content.splitlines() if line.strip())
        chapter.content = f"<html><body>{html_body}</body></html>"
        book.add_item(chapter)
        book.toc = (epub.Link("chap_01.xhtml", title, "chap1"),)
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = ["nav", chapter]
        epub.write_epub(str(target), book)
        return target

    raise ValueError(f"Unsupported output format: {fmt}")


async def process_job(
    bot: Bot,
    telegram_file_id: str,
    job,
    translate_fn: Callable[[str, str], Awaitable[str]] = translate_text_chunk,
) -> None:
    await bot.send_message(job.user_id, f"Job **#{job.job_id}** shuru ho gayi hai...", parse_mode="Markdown")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        in_path = tmp / job.file_name
        tg_file = await bot.get_file(telegram_file_id)
        await bot.download_file(tg_file.file_path, destination=str(in_path))

        raw_text = extract_text_from_file(in_path)
        translated_full = await translate_fn(raw_text, job.target_lang)
        chunks = split_translated_text(translated_full, job.split_size)

        stem = Path(job.file_name).stem
        for idx, chunk in enumerate(chunks, start=1):
            suffix = f"_part{idx}" if len(chunks) > 1 else ""
            out_file = write_output_file(
                content=chunk,
                out_format=job.output_format,
                out_path=tmp / f"{stem}_{job.target_lang}{suffix}",
                title=f"{stem}{suffix}",
                lang=job.target_lang,
            )
            await bot.send_document(
                chat_id=job.user_id,
                document=FSInputFile(str(out_file)),
                caption=f"#{job.job_id} — Part {idx}/{len(chunks)} ({job.output_format.upper()})",
    )
            
