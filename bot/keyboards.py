"""Клавиатуры: меню и шахматная доска из кнопок (нажмите фигуру, потом клетку)."""
import chess
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from .engine import LEVELS
from .game import Game
from .render import DEFAULT_THEME, THEMES

EMPTY = "\u2800"      # невидимый символ для пустой клетки
TARGET = "•"          # клетка, куда можно пойти
FILES = "abcdefgh"


def main_menu(links=None) -> InlineKeyboardMarkup:
    rows = []
    app = links.app() if links else ""
    if app:
        rows.append([InlineKeyboardButton(text="♟ Играть на доске", web_app=WebAppInfo(url=app), style="success")])
    if links and links.online_enabled:
        rows.append([
            InlineKeyboardButton(text="⚡ Найти соперника", web_app=WebAppInfo(url=links.app(mode="find")), style="primary"),
            InlineKeyboardButton(text="👥 Позвать друга", web_app=WebAppInfo(url=links.app(mode="invite")), style="primary"),
        ])
    else:
        rows.append([InlineKeyboardButton(text="👥 Играть с людьми", callback_data="menu:pvp")])
    rows += [
        [InlineKeyboardButton(text="🏆 Топ-30 игроков", web_app=WebAppInfo(url=links.app(mode="top")))
         if links and links.online_enabled else InlineKeyboardButton(text="🏆 Топ-30 игроков", callback_data="menu:top")],
        [InlineKeyboardButton(text="🤖 Играть с ботом в чате", callback_data="menu:bot")],
        [InlineKeyboardButton(text="🎨 Цвет доски в чате", callback_data="menu:theme"),
         InlineKeyboardButton(text="📖 Как играть", callback_data="menu:help")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def app_button(text: str, url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, web_app=WebAppInfo(url=url), style="success")]])


def theme_menu(current: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=("✅ " if key == current else "") + t["title"], callback_data=f"theme:{key}")]
        for key, t in THEMES.items()
    ]
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def level_menu() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=p["title"], callback_data=f"lvl:{key}")] for key, p in LEVELS.items()]
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def color_menu(level: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⚪ Белые", callback_data=f"color:{level}:w"),
            InlineKeyboardButton(text="⚫ Чёрные", callback_data=f"color:{level}:b"),
        ],
        [InlineKeyboardButton(text="🎲 Случайно", callback_data=f"color:{level}:r")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="menu:bot")],
    ])


def board_keyboard(game: Game) -> InlineKeyboardMarkup:
    board = game.board
    targets = game.legal_targets(game.selected) if game.selected is not None else set()
    last = board.peek() if board.move_stack else None
    # тёмные клетки красятся в цвет темы (Telegram умеет зелёный, синий и красный)
    dark_style = THEMES.get(game.theme, THEMES[DEFAULT_THEME]).get("button")

    ranks = range(7, -1, -1) if game.player_color == chess.WHITE else range(8)
    files = range(8) if game.player_color == chess.WHITE else range(7, -1, -1)

    rows = []
    for rank in ranks:
        row = []
        for file in files:
            sq = chess.square(file, rank)
            piece = board.piece_at(sq)
            text = piece.unicode_symbol() if piece else EMPTY
            if sq == game.selected:
                text = f"[{text}]"
            elif sq in targets:
                text = f"×{text}" if piece else TARGET
            elif last and sq in (last.from_square, last.to_square) and not piece:
                text = "◦"
            dark = (file + rank) % 2 == 0
            extra = {"style": dark_style} if dark and dark_style else {}
            row.append(InlineKeyboardButton(text=text, callback_data=f"sq:{game.id}:{sq}", **extra))
        rows.append(row)

    if game.pending_promotion:
        white = board.turn == chess.WHITE
        rows.append([
            InlineKeyboardButton(text=chess.Piece(pt, white).unicode_symbol(), callback_data=f"promo:{game.id}:{pt}")
            for pt in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT)
        ])

    if game.finished:
        rows.append([InlineKeyboardButton(text="🔄 Новая игра", callback_data="menu:bot"),
                     InlineKeyboardButton(text="🏠 Меню", callback_data="menu:main")])
    else:
        rows.append([InlineKeyboardButton(text="🏳️ Сдаться", callback_data=f"resign:{game.id}", style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


RU_PIECES = {chess.PAWN: "Пешка", chess.KNIGHT: "Конь", chess.BISHOP: "Слон",
             chess.ROOK: "Ладья", chess.QUEEN: "Ферзь", chess.KING: "Король"}


def describe_move(board: chess.Board, move: chess.Move) -> str:
    """Ход по-русски для позиции ДО хода: «Конь G1 → F3», «Пешка E4 × D5 (конь)»."""
    if board.is_castling(move):
        text = "Рокировка (длинная)" if chess.square_file(move.to_square) == 2 else "Рокировка (короткая)"
    else:
        piece = board.piece_at(move.from_square)
        frm, to = chess.square_name(move.from_square).upper(), chess.square_name(move.to_square).upper()
        if board.is_capture(move):
            victim = chess.PAWN if board.is_en_passant(move) else board.piece_at(move.to_square).piece_type
            text = f"{RU_PIECES[piece.piece_type]} {frm} × {to} ({RU_PIECES[victim].lower()})"
        else:
            text = f"{RU_PIECES[piece.piece_type]} {frm} → {to}"
        if move.promotion:
            text += f", стала: {RU_PIECES[move.promotion].lower()}"
    after = board.copy(stack=False)
    after.push(move)
    if after.is_checkmate():
        text += ", мат"
    elif after.is_check():
        text += ", шах"
    return text


def board_caption(game: Game, engine_name: str, status: str = "") -> str:
    board = game.board
    you = "белыми ⚪" if game.player_color == chess.WHITE else "чёрными ⚫"
    lines = [f"♟ Партия с ботом ({LEVELS[game.level]['title'].lower()}, {engine_name})", f"Вы играете {you}."]
    if board.move_stack:
        last = board.peek()
        tmp = board.copy()
        tmp.pop()
        lines.append(f"Последний ход: {describe_move(tmp, last)}")
    if game.finished:
        lines.append(game.result_text)
    elif status:
        lines.append(status)
    elif game.player_turn:
        check = " Вам шах!" if board.is_check() else ""
        lines.append(f"Ваш ход.{check} Нажмите фигуру, затем клетку, или напишите ход (например e2e4).")
    return "\n".join(lines)
