import chess
import chess.engine

engine = chess.engine.SimpleEngine.popen_uci(r"/Users/tejascavale/Downloads/stockfish/stockfish-macos-x86-64")

board = chess.Board()
while not board.is_game_over():
    result = engine.play(board, chess.engine.Limit(time=0.1))
    print(result.move)
    board.push(result.move)

engine.quit()