"""Точка входа: python -m bot.main"""
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web

from .config import load_config
from .engine import Engine
from .game import GameStore
from .handlers import router

WEBHOOK_PATH = "/webhook"


async def health(_: web.Request) -> web.Response:
    return web.Response(text="ok")


def build() -> tuple[Bot, Dispatcher, Engine]:
    config = load_config()
    bot = Bot(config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    engine = Engine(config.stockfish_path)
    dp = Dispatcher(store=GameStore(), engine=engine, config=config)
    dp.include_router(router)

    async def on_startup(bot: Bot) -> None:
        await engine.start()
        await bot.set_my_commands([
            BotCommand(command="start", description="Главное меню"),
            BotCommand(command="new", description="Новая партия с ботом"),
            BotCommand(command="theme", description="Цвет доски"),
            BotCommand(command="resign", description="Сдаться"),
            BotCommand(command="help", description="Как играть"),
        ])
        if config.webapp_url:
            # кнопка «Играть» слева от поля ввода сообщения
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="♟ Играть", web_app=WebAppInfo(url=config.webapp_url))
            )
        if config.webhook_url:
            await bot.set_webhook(config.webhook_url + WEBHOOK_PATH, drop_pending_updates=True)

    async def on_shutdown(bot: Bot) -> None:
        await engine.stop()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    return bot, dp, engine


def run_webhook(bot: Bot, dp: Dispatcher, port: int) -> None:
    """Режим для хостинга: Telegram сам присылает сообщения на наш адрес."""
    app = web.Application()
    app.router.add_get("/", health)
    SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    web.run_app(app, host="0.0.0.0", port=port)


async def run_polling(bot: Bot, dp: Dispatcher) -> None:
    """Режим для своего компьютера: бот сам опрашивает Telegram."""
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bot, dp, _ = build()
    config = dp["config"]
    if config.webhook_url:
        run_webhook(bot, dp, config.port)
    else:
        asyncio.run(run_polling(bot, dp))


if __name__ == "__main__":
    main()
