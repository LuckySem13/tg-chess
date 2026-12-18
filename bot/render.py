"""Рисует доску картинкой (PNG): цветные клетки, чёткие фигуры, подсветка ходов."""
import io
from functools import lru_cache
from pathlib import Path

import chess
from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).parent / "assets"
SQ = 80             # размер клетки в пикселях
MARGIN = 28         # поле для букв и цифр
SIZE = SQ * 8 + MARGIN * 2

# Цветовые темы доски: светлая клетка, тёмная клетка, рамка
THEMES = {
    "green": {"button": "success", "title": "🟩 Зелёная", "light": (238, 238, 210), "dark": (118, 150, 86), "frame": (49, 46, 43)},
    "brown": {"button": "danger", "title": "🟫 Деревянная", "light": (240, 217, 181), "dark": (181, 136, 99), "frame": (60, 45, 35)},
    "blue": {"button": "primary", "title": "🟦 Синяя", "light": (222, 227, 230), "dark": (115, 150, 180), "frame": (35, 45, 60)},
    "purple": {"button": "primary", "title": "🟪 Фиолетовая", "light": (235, 225, 245), "dark": (145, 115, 180), "frame": (45, 35, 60)},
}
DEFAULT_THEME = "green"
LAST_MOVE = (246, 230, 90)
SELECTED = (130, 190, 90)
CHECK = (230, 80, 70)
TARGET = (40, 40, 40, 90)

# заполненные силуэты (♚♛♜♝♞♟) и контуры (♔♕♖♗♘♙)
FILLED = {chess.KING: "♚", chess.QUEEN: "♛", chess.ROOK: "♜", chess.BISHOP: "♝", chess.KNIGHT: "♞", chess.PAWN: "♟"}
OUTLINE = {chess.KING: "♔", chess.QUEEN: "♕", chess.ROOK: "♖", chess.BISHOP: "♗", chess.KNIGHT: "♘", chess.PAWN: "♙"}


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(ASSETS / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)


@lru_cache(maxsize=None)
def _piece_image(piece_type: int, color: bool) -> Image.Image:
    """Фигура на прозрачном фоне, рисуется один раз и кэшируется."""
    scale = 4  # рисуем крупно и уменьшаем, чтобы края были гладкими
    s = SQ * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font = _font(int(s * 0.82))
    pos = (s / 2, s / 2 + s * 0.02)
    if color == chess.WHITE:
        d.text(pos, FILLED[piece_type], font=font, fill=(255, 255, 255), anchor="mm")
        d.text(pos, OUTLINE[piece_type], font=font, fill=(25, 25, 25), anchor="mm")
    else:
        # светлая обводка, чтобы чёрная фигура читалась на тёмной клетке
        d.text(pos, FILLED[piece_type], font=font, fill=(25, 25, 25), anchor="mm",
               stroke_width=int(s * 0.012), stroke_fill=(200, 200, 200))
    return img.resize((SQ, SQ), Image.LANCZOS)


def render_board(
    board: chess.Board,
    orientation: bool = chess.WHITE,
    selected: chess.Square | None = None,
    targets: set[chess.Square] | frozenset = frozenset(),
    theme: str = DEFAULT_THEME,
) -> bytes:
    t = THEMES.get(theme, THEMES[DEFAULT_THEME])
    img = Image.new("RGBA", (SIZE, SIZE), t["frame"])
    overlay = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    od = ImageDraw.Draw(overlay)
    last = board.peek() if board.move_stack else None
    check_sq = board.king(board.turn) if board.is_check() else None

    def xy(sq: chess.Square) -> tuple[int, int]:
        f, r = chess.square_file(sq), chess.square_rank(sq)
        col = f if orientation == chess.WHITE else 7 - f
        row = 7 - r if orientation == chess.WHITE else r
        return MARGIN + col * SQ, MARGIN + row * SQ

    for sq in chess.SQUARES:
        x, y = xy(sq)
        light = (chess.square_file(sq) + chess.square_rank(sq)) % 2 == 1
        color = t["light"] if light else t["dark"]
        if last and sq in (last.from_square, last.to_square):
            color = tuple((a + b) // 2 for a, b in zip(color, LAST_MOVE))
        if sq == selected:
            color = SELECTED
        if sq == check_sq:
            color = CHECK
        d.rectangle([x, y, x + SQ - 1, y + SQ - 1], fill=color)

    for sq in chess.SQUARES:
        piece = board.piece_at(sq)
        x, y = xy(sq)
        if piece:
            img.alpha_composite(_piece_image(piece.piece_type, piece.color), (x, y))
        if sq in targets:
            if piece:  # взятие: кольцо по краю клетки
                od.ellipse([x + 3, y + 3, x + SQ - 4, y + SQ - 4], outline=TARGET, width=7)
            else:
                r = SQ // 7
                od.ellipse([x + SQ // 2 - r, y + SQ // 2 - r, x + SQ // 2 + r, y + SQ // 2 + r], fill=TARGET)

    img = Image.alpha_composite(img, overlay)
    d = ImageDraw.Draw(img)
    font = _font(17, bold=True)
    for i in range(8):
        file_ch = "abcdefgh"[i if orientation == chess.WHITE else 7 - i]
        rank_ch = str(8 - i if orientation == chess.WHITE else i + 1)
        cx = MARGIN + i * SQ + SQ // 2
        cy = MARGIN + i * SQ + SQ // 2
        for y in (MARGIN // 2, SIZE - MARGIN // 2):
            d.text((cx, y), file_ch, font=font, fill=(235, 225, 210), anchor="mm")
        for x in (MARGIN // 2, SIZE - MARGIN // 2):
            d.text((x, cy), rank_ch, font=font, fill=(235, 225, 210), anchor="mm")

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()
