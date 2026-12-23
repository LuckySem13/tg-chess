"""Точка входа: python -m bot.main"""
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, WebAppInfo
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web

from .config import load_config
from .engine import Engine
from .game import GameStore
from .handlers import router
from .links import Links
from .online import Lobby, setup_online
from .storage import make_storage

WEBHOOK_PATH = "/webhook"
log = logging.getLogger(__name__)


async def health(_: web.Request) -> web.Response:
    return web.Response(text="ok")


def build():
    config = load_config()
    bot = Bot(config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    engine = Engine(config.stockfish_path)
    links = Links(config.webapp_url, config.public_url)

    async def notify(user_id: int, text: str) -> None:
        """Сообщение игроку от бота, если он закрыл доску (например, соперник сделал ход)."""
        url = links.app()
        markup = None
        if url:
            markup = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="♟ Открыть доску", web_app=WebAppInfo(url=url), style="success")
            ]])
        try:
            await bot.send_message(user_id, text, reply_markup=markup, parse_mode=None)
        except Exception as e:
            log.info("Не удалось отправить уведомление %s: %s", user_id, e)

    storage = make_storage(config.database_url)
    lobby = Lobby(config.bot_token, notify=notify, storage=storage)
    dp = Dispatcher(store=GameStore(), engine=engine, config=config, links=links, lobby=lobby, ratings=storage)
    dp.include_router(router)

    async def on_startup(bot: Bot) -> None:
        await engine.start()
        await storage.start()
        me = await bot.get_me()
        links.bot_username = me.username or ""
        await bot.set_my_commands([
            BotCommand(command="start", description="Главное меню"),
            BotCommand(command="play", description="Открыть доску"),
            BotCommand(command="invite", description="Пригласить друга"),
            BotCommand(command="top", description="Топ-30 игроков"),
            BotCommand(command="new", description="Партия с ботом в чате"),
            BotCommand(command="theme", description="Цвет доски в чате"),
            BotCommand(command="resign", description="Сдаться"),
            BotCommand(command="help", description="Как играть"),
        ])
        if links.app():
            # кнопка «Играть» слева от поля ввода сообщения
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="♟ Играть", web_app=WebAppInfo(url=links.app()))
            )
        if config.webhook_url:
            await bot.set_webhook(config.webhook_url + WEBHOOK_PATH, drop_pending_updates=True)
        log.info("Доска: %s | онлайн: %s", links.app() or "нет", "да" if links.online_enabled else "нет (нужен PUBLIC_URL)")

    async def on_shutdown(bot: Bot) -> None:
        await engine.stop()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    return bot, dp, lobby, config


def make_app(lobby: Lobby) -> web.Application:
    app = web.Application()
    app.router.add_get("/", health)
    setup_online(app, lobby)
    return app


def run_webhook(bot: Bot, dp: Dispatcher, lobby: Lobby, port: int) -> None:
    """Режим для хостинга: Telegram сам присылает сообщения на наш адрес."""
    app = make_app(lobby)
    SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    web.run_app(app, host="0.0.0.0", port=port)


async def run_polling(bot: Bot, dp: Dispatcher, lobby: Lobby, port: int) -> None:
    """Режим для своего компьютера: бот сам опрашивает Telegram, игровой сервер слушает порт."""
    runner = web.AppRunner(make_app(lobby))
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", port).start()
        log.info("Игровой сервер слушает порт %s", port)
    except OSError as e:
        log.warning("Игровой сервер не запущен (порт %s занят?): %s", port, e)
    info = await bot.get_webhook_info()
    if info.url:
        # бот уже работает на сервере (Render); запуск здесь отключил бы его
        log.error("Бот уже запущен на сервере (%s). Закройте это окно: второй запуск сломает бота на сервере.", info.url)
        await runner.cleanup()
        return
    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bot, dp, lobby, config = build()
    if config.webhook_url:
        run_webhook(bot, dp, lobby, config.port)
    else:
        asyncio.run(run_polling(bot, dp, lobby, config.port))


if __name__ == "__main__":
    main()
