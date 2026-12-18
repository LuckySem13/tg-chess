"""Обработчики команд, кнопок и текстовых ходов."""
import logging
import random

import chess
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import BufferedInputFile, CallbackQuery, InputMediaPhoto, Message

from . import keyboards as kb
from .engine import LEVELS, Engine
from .game import Game, GameStore, outcome_text
from .render import THEMES, render_board

log = logging.getLogger(__name__)
router = Router()

ONLINE_OFF = (
    "Онлайн-игра работает, когда бот запущен на сервере (Render). "
    "На домашнем компьютере доступна игра с ботом."
)

WELCOME = (
    "♟ <b>Шахматы</b>\n\n"
    "Играйте против бота, с друзьями или со случайным соперником прямо в Telegram.\n"
    "Выберите режим:"
)

HELP = (
    "📖 <b>Как играть</b>\n\n"
    "• Нажмите на свою фигуру, клетки для хода отметятся «•» (или «×», если там можно взять фигуру).\n"
    "• Нажмите на нужную клетку, и ход сделан.\n"
    "• Можно писать ход текстом: <code>e2e4</code>, <code>Nf3</code>, <code>O-O</code>.\n"
    "• ♔♕♖♗♘♙ это белые фигуры, ♚♛♜♝♞♟ это чёрные.\n\n"
    "Команды: /start меню, /new новая партия с ботом, /theme цвет доски, /resign сдаться."
)


async def render(bot: Bot, chat_id: int, game: Game, engine: Engine, status: str = "", theme: str | None = None) -> None:
    """Показывает доску картинкой; кнопки под ней служат для ходов."""
    if theme is not None:
        game.theme = theme
    targets = game.legal_targets(game.selected) if game.selected is not None else set()
    png = render_board(game.board, game.player_color, game.selected, targets, game.theme)
    photo = BufferedInputFile(png, filename="board.png")
    caption = kb.board_caption(game, engine.name, status)
    markup = kb.board_keyboard(game)
    if game.message_id is not None:
        try:
            await bot.edit_message_media(
                chat_id=chat_id,
                message_id=game.message_id,
                media=InputMediaPhoto(media=photo, caption=caption, parse_mode=None),
                reply_markup=markup,
            )
            return
        except TelegramBadRequest as e:
            if "message is not modified" in str(e):
                return
            log.warning("Не удалось обновить доску, отправляю заново: %s", e)
            photo = BufferedInputFile(png, filename="board.png")
    msg = await bot.send_photo(chat_id, photo, caption=caption, reply_markup=markup, parse_mode=None)
    game.message_id = msg.message_id


def check_finished(game: Game) -> bool:
    if game.board.is_game_over(claim_draw=True):
        game.finished = True
        game.result_text = outcome_text(game.board, game.player_color)
    return game.finished


async def bot_turn(bot: Bot, chat_id: int, game: Game, engine: Engine) -> None:
    await render(bot, chat_id, game, engine, status="🤖 Бот думает…")
    move = await engine.choose_move(game.board, game.level)
    if game.finished:  # игрок мог сдаться, пока бот думал
        return
    game.board.push(move)
    check_finished(game)
    await render(bot, chat_id, game, engine)


async def player_move(bot: Bot, chat_id: int, game: Game, engine: Engine, move: chess.Move) -> None:
    game.board.push(move)
    game.selected = None
    game.pending_promotion = None
    if check_finished(game):
        await render(bot, chat_id, game, engine)
        return
    await bot_turn(bot, chat_id, game, engine)


# ---------- Команды ----------

@router.message(CommandStart(deep_link=True))
async def cmd_start_link(message: Message, command: CommandObject, links) -> None:
    """Ссылка-приглашение вида t.me/bot?start=join_CODE."""
    arg = command.args or ""
    if arg.startswith("join_") and links.online_enabled:
        code = arg[5:]
        await message.answer(
            "♟ Вас пригласили сыграть в шахматы! Нажмите кнопку, чтобы открыть доску и начать партию.",
            reply_markup=kb.app_button("♟ Принять приглашение", links.app(join=code)),
        )
        return
    await message.answer(WELCOME, reply_markup=kb.main_menu(links))


@router.message(Command("play"))
async def cmd_play(message: Message, links) -> None:
    if not links.app():
        await message.answer("Доска пока не подключена (нужен WEBAPP_URL).")
        return
    await message.answer("Откройте доску:", reply_markup=kb.app_button("♟ Играть на доске", links.app()))


@router.message(Command("invite"))
async def cmd_invite(message: Message, links) -> None:
    if not links.online_enabled:
        await message.answer(ONLINE_OFF)
        return
    await message.answer(
        "Откройте доску, и я создам ссылку-приглашение, которую можно отправить другу:",
        reply_markup=kb.app_button("👥 Пригласить друга", links.app(mode="invite")),
    )


@router.message(Command("top"))
async def cmd_top(message: Message, ratings) -> None:
    await message.answer(await top_text(ratings, message.from_user.id), parse_mode=None)


@router.callback_query(F.data == "menu:top")
async def cb_top(call: CallbackQuery, ratings) -> None:
    await call.message.answer(await top_text(ratings, call.from_user.id), parse_mode=None)
    await call.answer()


async def top_text(storage, user_id: int) -> str:
    top = await storage.top(30)
    if not top:
        return "🏆 Рейтинг пока пуст. Сыграйте онлайн-партию и станьте первым!"
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["🏆 Топ-30 игроков", ""]
    for i, s in enumerate(top, 1):
        mark = " ← вы" if s.id == user_id else ""
        lines.append(f"{medals.get(i, f'{i}.')} {s.name} — {s.rating} ({s.wins}/{s.draws}/{s.losses}){mark}")
    me = await storage.get(user_id)
    rank = await storage.rank(user_id)
    lines.append("")
    if rank:
        lines.append(f"Ваш рейтинг: {me.rating}, место: {rank}. Победы/ничьи/поражения: {me.wins}/{me.draws}/{me.losses}.")
    else:
        lines.append(f"Ваш рейтинг: {me.rating}. Сыграйте онлайн-партию, чтобы попасть в таблицу.")
    return "\n".join(lines)


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message, links) -> None:
    await message.answer(WELCOME, reply_markup=kb.main_menu(links))


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP)


@router.message(Command("theme"))
async def cmd_theme(message: Message, store: GameStore) -> None:
    await message.answer("🎨 Выберите цвет доски:", reply_markup=kb.theme_menu(store.theme(message.from_user.id)))


@router.message(Command("new"))
async def cmd_new(message: Message) -> None:
    await message.answer("Выберите сложность:", reply_markup=kb.level_menu())


@router.message(Command("resign"))
async def cmd_resign(message: Message, bot: Bot, store: GameStore, engine: Engine) -> None:
    game = store.get(message.from_user.id)
    if not game or game.finished:
        await message.answer("Сейчас нет активной партии. /new чтобы начать.")
        return
    game.finished = True
    game.result_text = "🏳️ Вы сдались. Победил бот."
    await render(bot, message.chat.id, game, engine)


# ---------- Меню ----------

@router.callback_query(F.data == "menu:main")
async def cb_main(call: CallbackQuery, links) -> None:
    if call.message.photo:
        await call.message.answer(WELCOME, reply_markup=kb.main_menu(links))
    else:
        await call.message.edit_text(WELCOME, reply_markup=kb.main_menu(links))
    await call.answer()


@router.callback_query(F.data == "menu:theme")
async def cb_theme_menu(call: CallbackQuery, store: GameStore) -> None:
    await call.message.edit_text(
        "🎨 Выберите цвет доски:", reply_markup=kb.theme_menu(store.theme(call.from_user.id))
    )
    await call.answer()


@router.callback_query(F.data.startswith("theme:"))
async def cb_theme(call: CallbackQuery, bot: Bot, store: GameStore, engine: Engine) -> None:
    theme = call.data.split(":")[1]
    if theme not in THEMES:
        await call.answer()
        return
    store.set_theme(call.from_user.id, theme)
    await call.message.edit_text("🎨 Выберите цвет доски:", reply_markup=kb.theme_menu(theme))
    await call.answer(f"Цвет доски: {THEMES[theme]['title']}")
    game = store.get(call.from_user.id)
    if game and not game.finished:
        await render(bot, call.message.chat.id, game, engine, theme=theme)


@router.callback_query(F.data == "menu:help")
async def cb_help(call: CallbackQuery) -> None:
    await call.message.answer(HELP)
    await call.answer()


@router.callback_query(F.data == "menu:pvp")
async def cb_pvp(call: CallbackQuery) -> None:
    await call.answer(ONLINE_OFF, show_alert=True)


@router.callback_query(F.data == "menu:bot")
async def cb_bot(call: CallbackQuery) -> None:
    await call.message.answer("Выберите сложность:", reply_markup=kb.level_menu())
    await call.answer()


@router.callback_query(F.data.startswith("lvl:"))
async def cb_level(call: CallbackQuery) -> None:
    level = call.data.split(":")[1]
    if level not in LEVELS:
        await call.answer()
        return
    await call.message.edit_text(
        f"Сложность: {LEVELS[level]['title']}. Каким цветом играете?", reply_markup=kb.color_menu(level)
    )
    await call.answer()


@router.callback_query(F.data.startswith("color:"))
async def cb_color(call: CallbackQuery, bot: Bot, store: GameStore, engine: Engine) -> None:
    _, level, c = call.data.split(":")
    if level not in LEVELS:
        await call.answer()
        return
    color = {"w": chess.WHITE, "b": chess.BLACK}.get(c, random.choice([chess.WHITE, chess.BLACK]))
    game = store.create(call.from_user.id, color, level)
    game.theme = store.theme(call.from_user.id)
    await call.answer("Партия началась!")
    try:
        await call.message.delete()
    except TelegramBadRequest:
        pass
    if color == chess.WHITE:
        await render(bot, call.message.chat.id, game, engine)
    else:
        await bot_turn(bot, call.message.chat.id, game, engine)


# ---------- Ходы ----------

def _current_game(call: CallbackQuery, store: GameStore) -> Game | None:
    game_id = int(call.data.split(":")[1])
    game = store.get(call.from_user.id)
    if not game or game.id != game_id:
        return None
    return game


@router.callback_query(F.data.startswith("sq:"))
async def cb_square(call: CallbackQuery, bot: Bot, store: GameStore, engine: Engine) -> None:
    game = _current_game(call, store)
    if not game:
        await call.answer("Эта партия уже не активна.")
        return
    if game.finished:
        await call.answer("Партия окончена.")
        return
    if not game.player_turn:
        await call.answer("Сейчас ход бота, подождите.")
        return
    if game.pending_promotion:
        await call.answer("Выберите фигуру для превращения пешки внизу.")
        return

    sq = int(call.data.split(":")[2])
    piece = game.board.piece_at(sq)

    if game.selected is not None and sq in game.legal_targets(game.selected):
        moves = game.find_move(game.selected, sq)
        await call.answer()
        if len(moves) > 1:  # превращение пешки
            game.pending_promotion = (game.selected, sq)
            await render(bot, call.message.chat.id, game, engine, status="Во что превратить пешку?")
            return
        await player_move(bot, call.message.chat.id, game, engine, moves[0])
        return

    if piece and piece.color == game.player_color:
        if not game.legal_targets(sq):
            await call.answer("Этой фигурой сейчас нельзя ходить.")
            return
        game.selected = None if game.selected == sq else sq
        await call.answer()
        await render(bot, call.message.chat.id, game, engine)
        return

    if game.selected is not None:
        game.selected = None
        await call.answer("Сюда пойти нельзя.")
        await render(bot, call.message.chat.id, game, engine)
        return
    await call.answer("Нажмите на свою фигуру.")


@router.callback_query(F.data.startswith("promo:"))
async def cb_promo(call: CallbackQuery, bot: Bot, store: GameStore, engine: Engine) -> None:
    game = _current_game(call, store)
    if not game or not game.pending_promotion or not game.player_turn:
        await call.answer()
        return
    piece_type = int(call.data.split(":")[2])
    from_sq, to_sq = game.pending_promotion
    move = chess.Move(from_sq, to_sq, promotion=piece_type)
    await call.answer()
    if move in game.board.legal_moves:
        await player_move(bot, call.message.chat.id, game, engine, move)


@router.callback_query(F.data.startswith("resign:"))
async def cb_resign(call: CallbackQuery, bot: Bot, store: GameStore, engine: Engine) -> None:
    game = _current_game(call, store)
    if not game or game.finished:
        await call.answer()
        return
    game.finished = True
    game.selected = None
    game.pending_promotion = None
    game.result_text = "🏳️ Вы сдались. Победил бот."
    await call.answer()
    await render(bot, call.message.chat.id, game, engine)


@router.message(F.text & ~F.text.startswith("/"))
async def text_move(message: Message, bot: Bot, store: GameStore, engine: Engine) -> None:
    game = store.get(message.from_user.id)
    if not game or game.finished:
        await message.answer("Нажмите /start, чтобы начать игру.")
        return
    if not game.player_turn:
        await message.answer("Сейчас ход бота, подождите.")
        return
    move = game.parse_text_move(message.text)
    if move is None:
        await message.answer("Не понял ход или он невозможен. Пример: e2e4 или Nf3.")
        return
    # Переносим доску вниз чата: старое сообщение без кнопок, новое с доской
    if game.message_id:
        try:
            await bot.edit_message_reply_markup(chat_id=message.chat.id, message_id=game.message_id, reply_markup=None)
        except TelegramBadRequest:
            pass
    game.message_id = None
    await player_move(bot, message.chat.id, game, engine, move)
