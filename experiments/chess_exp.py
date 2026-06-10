"""Sanity check: Stockfish self-play. Verifies the engine integration works."""

import shutil
import sys

import chess
import chess.engine

stockfish_path = shutil.which("stockfish")
if not stockfish_path:
    sys.exit("Stockfish not found on PATH. Install it (e.g. `brew install stockfish`).")

engine = chess.engine.SimpleEngine.popen_uci(stockfish_path)

board = chess.Board()
while not board.is_game_over():
    result = engine.play(board, chess.engine.Limit(time=0.1))
    print(result.move)
    board.push(result.move)

engine.quit()
