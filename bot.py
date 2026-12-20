import os
import re
import subprocess
import tempfile
import asyncio
import edge_tts
from openai import OpenAI
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, filters, ContextTypes

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
OPENAI_API_KEY = os.environ["OPENAI_API_KEY"]
TARGET_LANG = os.getenv("TARGET_LANG", "Hindi")
TTS_VOICE = os.getenv("TTS_VOICE", "hi-IN-SwaraNeural")

client = OpenAI(api_key=OPENAI_API_KEY)

def clean_transcript(text: str) -> str:
    text = re.sub(r"\[[^\]]*\]|\([^\)]*\)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text

async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.video:
        return

    status = await msg.reply_text("Video download ho rahi hai...")
    with tempfile.TemporaryDirectory() as tmp:
        in_mp4 = os.path.join(tmp, "input.mp4")
        wav_path = os.path.join(tmp, "audio.wav")
        tts_mp3 = os.path.join(tmp, "voice.mp3")
        out_mp4 = os.path.join(tmp, "output.mp4")

        tg_file = await msg.video.get_file()
        await tg_file.download_to_drive(in_mp4)

        await status.edit_text("Audio nikal raha hoon...")
        subprocess.run(
            ["ffmpeg", "-y", "-i", in_mp4, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", wav_path],
            check=True
        )

        await status.edit_text("Transcribe aur translate ho raha hai...")
        with open(wav_path, "rb") as f:
            tr = client.audio.transcriptions.create(model="whisper-1", file=f)

        cleaned = clean_transcript(tr.text)
        chat = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": f"Translate into natural {TARGET_LANG} voiceover. Output only the translation, no brackets or notes."},
                {"role": "user", "content": cleaned},
            ],
        )
        translated = chat.choices[0].message.content.strip()

        await status.edit_text("Voiceover ban raha hai...")
        await edge_tts.Communicate(translated, TTS_VOICE).save(tts_mp3)

        await status.edit_text("Video merge ho rahi hai...")
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", in_mp4, "-i", tts_mp3,
                "-c:v", "copy", "-map", "0:v:0", "-map", "1:a:0", "-shortest",
                out_mp4
            ],
            check=True
        )

        await msg.reply_video(video=open(out_mp4, "rb"), caption=f"Translated ({TARGET_LANG})")
        await status.delete()

def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.VIDEO, handle_video))
    app.run_polling()

if __name__ == "__main__":
    main()
  
