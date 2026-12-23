"""Console Telegram-only broadcast. SQLite journal survives container restarts."""

import argparse
import asyncio
import fcntl
import hashlib
import sqlite3
from pathlib import Path


async def main():
    parser = argparse.ArgumentParser(description="Кружок всем активным Telegram-получателям")
    parser.add_argument("video", type=Path)
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    if not args.video.is_file():
        parser.error("Видеофайл не найден")

    import asyncpg
    from aiogram import Bot
    from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
    from aiogram.types import FSInputFile
    from config import DATABASE_URL, TOKEN

    if not TOKEN or not DATABASE_URL:
        parser.error("Нужны BOT_TOKEN и DATABASE_URL")
    connection = await asyncpg.connect(DATABASE_URL, timeout=15)
    try:
        rows = await connection.fetch(
            """SELECT DISTINCT chat_id FROM tg_users
               WHERE chat_id > 0 AND COALESCE(is_blocked, FALSE) = FALSE
               ORDER BY chat_id"""
        )
    finally:
        await connection.close()
    print(f"Активных Telegram-получателей: {len(rows)}. ВК не включён.", flush=True)
    if not args.send:
        print("Отправки нет. Для запуска добавь --send.")
        return
    if not rows:
        raise SystemExit("Получателей нет")

    with args.video.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    journal_path = args.video.parent / f"video-note-{digest}.sqlite3"
    lock = journal_path.with_suffix(".lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise SystemExit("Этот кружок уже рассылается другим процессом")

    journal = sqlite3.connect(journal_path)
    bot = Bot(TOKEN)
    try:
        journal.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        journal.execute("CREATE TABLE IF NOT EXISTS recipients (chat_id INTEGER PRIMARY KEY, status TEXT NOT NULL)")
        bot_id = str((await bot.get_me()).id)
        previous_bot = journal.execute("SELECT value FROM meta WHERE key='bot_id'").fetchone()
        if previous_bot and previous_bot[0] != bot_id:
            raise SystemExit("Журнал принадлежит другому боту. Отправка остановлена")
        if not previous_bot:
            journal.execute("INSERT INTO meta VALUES ('bot_id', ?)", (bot_id,))
            journal.executemany("INSERT INTO recipients VALUES (?, 'pending')", [(r["chat_id"],) for r in rows])
            journal.commit()
        cached = journal.execute("SELECT value FROM meta WHERE key='file_id'").fetchone()
        file_id = cached[0] if cached else None
        pending = journal.execute("SELECT chat_id FROM recipients WHERE status='pending' ORDER BY chat_id").fetchall()
        print(f"Осталось отправить: {len(pending)}. Журнал: {journal_path.name}", flush=True)
        for index, (chat_id,) in enumerate(pending, 1):
            # A crash or uncertain network result must never cause an automatic duplicate.
            journal.execute("UPDATE recipients SET status='uncertain' WHERE chat_id=?", (chat_id,))
            journal.commit()
            try:
                for attempt in range(5):
                    try:
                        message = await bot.send_video_note(
                            chat_id=chat_id,
                            video_note=file_id or FSInputFile(args.video),
                            request_timeout=300,
                        )
                        if message.video_note is None:
                            raise RuntimeError("Telegram не вернул video_note")
                        file_id = message.video_note.file_id
                        journal.execute("INSERT OR REPLACE INTO meta VALUES ('file_id', ?)", (file_id,))
                        journal.execute("UPDATE recipients SET status='sent' WHERE chat_id=?", (chat_id,))
                        journal.commit()
                        break
                    except TelegramRetryAfter as exc:
                        if attempt == 4 or exc.retry_after > 300:
                            raise
                        await asyncio.sleep(exc.retry_after + 1)
            except TelegramAPIError as exc:
                journal.execute("UPDATE recipients SET status='failed' WHERE chat_id=?", (chat_id,))
                journal.commit()
                print(f"Telegram отклонил отправку ({chat_id}): {exc.message.replace(TOKEN, '[скрыто]')}", flush=True)
            except Exception as exc:
                print(f"Неясный результат ({chat_id}): {type(exc).__name__}. Повтора не будет.", flush=True)
            if index % 25 == 0:
                print(f"Обработано {index}/{len(pending)}", flush=True)
            await asyncio.sleep(0.1)
        counts = dict(journal.execute("SELECT status, COUNT(*) FROM recipients GROUP BY status"))
        print(f"Итог: доставлено {counts.get('sent', 0)}, ошибок {counts.get('failed', 0)}, "
              f"неясных результатов {counts.get('uncertain', 0)}, осталось {counts.get('pending', 0)}.", flush=True)
        print("Повторный запуск с тем же файлом продолжит рассылку без повтора уже обработанных адресатов.", flush=True)
        if counts.get("failed") or counts.get("uncertain"):
            raise SystemExit(1)
    finally:
        await bot.session.close()
        journal.close()
        lock.close()


if __name__ == "__main__":
    asyncio.run(main())
