"""Компьютерный соперник: Stockfish, а если его нет, встроенный простой движок."""
import asyncio
import logging
import random
import shutil

import chess
import chess.engine

log = logging.getLogger(__name__)

# Уровни сложности: параметры для Stockfish и глубина для встроенного движка
LEVELS = {
    "easy": {"title": "Лёгкий", "skill": 0, "time": 0.05, "depth": 1, "noise": 0.6},
    "medium": {"title": "Средний", "skill": 8, "time": 0.3, "depth": 2, "noise": 0.15},
    "hard": {"title": "Сложный", "skill": 20, "time": 1.0, "depth": 3, "noise": 0.0},
}

PIECE_VALUES = {
    chess.PAWN: 100,
    chess.KNIGHT: 320,
    chess.BISHOP: 330,
    chess.ROOK: 500,
    chess.QUEEN: 900,
    chess.KING: 0,
}


class Engine:
    def __init__(self, stockfish_path: str):
        self._path = shutil.which(stockfish_path)
        self._engine: chess.engine.UciProtocol | None = None
        self._lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return "Stockfish" if self._engine else "встроенный движок"

    async def start(self) -> None:
        if not self._path:
            log.warning("Stockfish не найден, используется встроенный движок")
            return
        try:
            _, self._engine = await chess.engine.popen_uci(self._path)
            log.info("Stockfish запущен: %s", self._path)
        except Exception:
            log.exception("Не удалось запустить Stockfish, используется встроенный движок")
            self._engine = None

    async def stop(self) -> None:
        if self._engine:
            try:
                await self._engine.quit()
            except Exception:
                pass

    async def choose_move(self, board: chess.Board, level: str) -> chess.Move:
        params = LEVELS[level]
        if self._engine:
            try:
                async with self._lock:
                    await self._engine.configure({"Skill Level": params["skill"]})
                    result = await self._engine.play(board, chess.engine.Limit(time=params["time"]))
                if result.move:
                    return result.move
            except Exception:
                log.exception("Ошибка Stockfish, ход сделает встроенный движок")
        return await asyncio.to_thread(simple_move, board.copy(), params["depth"], params["noise"])


# ---------- Встроенный движок (минимакс с альфа-бета отсечением) ----------

def _evaluate(board: chess.Board) -> int:
    """Оценка позиции с точки зрения стороны, которая ходит."""
    if board.is_checkmate():
        return -100_000
    if board.is_game_over():
        return 0
    score = 0
    for piece_type, value in PIECE_VALUES.items():
        score += value * (len(board.pieces(piece_type, chess.WHITE)) - len(board.pieces(piece_type, chess.BLACK)))
    # небольшой бонус за центр и подвижность
    for sq in (chess.D4, chess.E4, chess.D5, chess.E5):
        piece = board.piece_at(sq)
        if piece:
            score += 15 if piece.color == chess.WHITE else -15
    return score if board.turn == chess.WHITE else -score


def _ordered_moves(board: chess.Board) -> list[chess.Move]:
    return sorted(board.legal_moves, key=lambda m: (board.is_capture(m), m.promotion is not None), reverse=True)


def _negamax(board: chess.Board, depth: int, alpha: int, beta: int) -> int:
    if depth == 0 or board.is_game_over():
        return _evaluate(board)
    best = -1_000_000
    for move in _ordered_moves(board):
        board.push(move)
        score = -_negamax(board, depth - 1, -beta, -alpha)
        board.pop()
        if score > best:
            best = score
        alpha = max(alpha, score)
        if alpha >= beta:
            break
    return best


def simple_move(board: chess.Board, depth: int, noise: float) -> chess.Move:
    moves = list(board.legal_moves)
    if noise and random.random() < noise:
        return random.choice(moves)
    scored = []
    for move in _ordered_moves(board):
        board.push(move)
        scored.append((-_negamax(board, depth - 1, -1_000_000, 1_000_000), move))
        board.pop()
    best_score = max(s for s, _ in scored)
    return random.choice([m for s, m in scored if s == best_score])
