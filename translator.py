import os
from typing import List
from google import genai

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")


def chunk_for_prompt(text: str, max_chars: int = 6000) -> List[str]:
    if len(text) <= max_chars:
        return [text]
    chunks: List[str] = []
    buf: List[str] = []
    size = 0
    for line in text.splitlines(keepends=True):
        if buf and size + len(line) > max_chars:
            chunks.append("".join(buf))
            buf = [line]
            size = len(line)
        else:
            buf.append(line)
            size += len(line)
    if buf:
        chunks.append("".join(buf))
    return chunks


async def translate_document_text(text: str, target_lang: str) -> str:
    if not text.strip():
        return ""

    parts = chunk_for_prompt(text, max_chars=6000)
    translated_parts: List[str] = []

    async with genai.Client().aio as aclient:
        for part in parts:
            prompt = (
                f"Translate the following text accurately into language code '{target_lang}'. "
                f"Preserve paragraphs, formatting, and names. Output ONLY the translated text.\n\n"
                f"{part}"
            )
            resp = await aclient.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
            )
            translated_parts.append(resp.text or "")

    return "\n\n".join(translated_parts)
  
