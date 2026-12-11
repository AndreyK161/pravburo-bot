import asyncio

from aiogram import Bot

from config import TOKEN
from database import init_db_pool, close_db_pool
from handlers import dp
from scheduler import run_scheduler
from start_events import initialize_tracking, delivery_loop


async def main() -> None:
    await init_db_pool()
    await initialize_tracking()
    bot = Bot(token=TOKEN)
    scheduler_task = asyncio.create_task(run_scheduler(bot))
    analytics_task = asyncio.create_task(delivery_loop(bot.id))
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        analytics_task.cancel()
        await asyncio.gather(scheduler_task, analytics_task, return_exceptions=True)
        await bot.session.close()
        await close_db_pool()


if __name__ == "__main__":
    asyncio.run(main())
