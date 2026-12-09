import asyncio
from dataclasses import dataclass
from typing import List
from aiogram import Bot

from translator import translate_document_text
from worker import process_job


@dataclass
class QueueJob:
    job_id: int
    user_id: int
    file_id: str
    file_name: str
    file_size: int
    target_lang: str
    output_format: str
    split_size: str
    status: str = "Queued"


class JobQueueManager:
    def __init__(self) -> None:
        self.jobs: List[QueueJob] = []
        self._counter = 0
        self._event = asyncio.Event()
        self._current_job_id: int | None = None

    def enqueue(
        self,
        user_id: int,
        file_id: str,
        file_name: str,
        file_size: int,
        target_lang: str,
        output_format: str,
        split_size: str,
    ) -> QueueJob:
        self._counter += 1
        job = QueueJob(
            job_id=self._counter,
            user_id=user_id,
            file_id=file_id,
            file_name=file_name,
            file_size=file_size,
            target_lang=target_lang,
            output_format=output_format,
            split_size=split_size,
        )
        self.jobs.append(job)
        self._event.set()
        return job

    def cancel_user_jobs(self, user_id: int) -> int:
        before = len(self.jobs)
        self.jobs = [
            j for j in self.jobs
            if not (j.user_id == user_id and j.job_id != self._current_job_id)
        ]
        return before - len(self.jobs)

    async def run_loop(self, bot: Bot) -> None:
        while True:
            if not self.jobs:
                self._event.clear()
                await self._event.wait()
                continue

            job = self.jobs[0]
            self._current_job_id = job.job_id
            job.status = "Processing"
            try:
                await process_job(
                    bot=bot,
                    telegram_file_id=job.file_id,
                    job=job,
                    translate_fn=translate_document_text,
                )
            except Exception as exc:
                await bot.send_message(
                    job.user_id,
                    f"Job **#{job.job_id}** mein error aaya: `{str(exc)[:200]}`",
                    parse_mode="Markdown",
                )
            finally:
                self._current_job_id = None
                if self.jobs and self.jobs[0].job_id == job.job_id:
                    self.jobs.pop(0)
                  
