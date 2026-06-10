#!/usr/bin/env python3
"""
Claude models vs Stockfish chess tournament.
Each model plays one game as White; Stockfish plays Black at skill level 10 (~1800 ELO).
Outputs individual PGN files per model + a combined PGN + a summary table.

Usage:
    export ANTHROPIC_API_KEY="sk-ant-..."
    python chess_vs_stockfish.py
"""

import os
import re
import argparse
import shutil
import sys
import time
import chess
import chess.engine
import chess.pgn
import anthropic
from datetime import datetime

API_KEY = os.environ["ANTHROPIC_API_KEY"]

# Default roster — override with --models id1,id2,...
MODELS = [
    ("claude-haiku-4-5-20251001", "Claude Haiku 4.5"),
    ("claude-sonnet-4-6",         "Claude Sonnet 4"),
    ("claude-opus-4-8",           "Claude Opus 4"),
    ("claude-fable-5",            "Claude Fable 5"),
]

STOCKFISH_SKILL = 10      # 0–20; ~10 ≈ 1800 ELO
STOCKFISH_TIME  = 0.1     # seconds per move
MAX_MOVES       = 150     # safety cap
MAX_RETRIES     = 4       # retries if the model returns an illegal/unparseable move


def parse_args():
    p = argparse.ArgumentParser(description="Claude models (stateless prompting) vs Stockfish")
    p.add_argument("--models", default=None,
                   help="Comma-separated Anthropic model IDs (default: built-in roster)")
    p.add_argument("--skill", type=int, default=STOCKFISH_SKILL,
                   help=f"Stockfish skill level 0-20 (default: {STOCKFISH_SKILL})")
    p.add_argument("--move-time", type=float, default=STOCKFISH_TIME,
                   help=f"Stockfish seconds per move (default: {STOCKFISH_TIME})")
    p.add_argument("--stockfish", default=None,
                   help="Path to stockfish binary (default: auto-detect on PATH)")
    p.add_argument("--output-dir", default="games",
                   help="Directory for PGN output (default: games/)")
    return p.parse_args()

# ── prompting ─────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are a competitive chess engine. Your only job is to choose the best legal move.

Rules for your response:
1. Output ONLY a single chess move in Standard Algebraic Notation (SAN).
2. The move MUST appear exactly in the provided legal-moves list.
3. Do NOT include any explanation, punctuation, move numbers, or extra text.
4. Examples of valid responses: "e4", "Nf3", "O-O", "Rxe8+", "exd5"
"""

def build_user_prompt(board: chess.Board, legal_san: list[str], attempt: int) -> str:
    fen = board.fen()
    moves_str = "  ".join(legal_san)
    color = "White" if board.turn == chess.WHITE else "Black"

    prompt = f"""You are playing {color}.

Current position (FEN):
{fen}

Legal moves ({len(legal_san)} available):
{moves_str}

{'⚠️  Previous response was invalid. ' if attempt > 0 else ''}Choose ONE move from the legal moves list above.
Respond with ONLY the move, nothing else."""
    return prompt

# ── move extraction ───────────────────────────────────────────────────────────

def extract_move(response_text: str, board: chess.Board) -> chess.Move | None:
    """Try increasingly lenient methods to parse a move from the model response."""
    legal_san = {board.san(m): m for m in board.legal_moves}
    legal_uci = {m.uci(): m      for m in board.legal_moves}
    text = response_text.strip()

    if text in legal_san:
        return legal_san[text]
    if text in legal_uci:
        return legal_uci[text]

    first = text.split()[0].rstrip(".,!?") if text.split() else ""
    if first in legal_san:
        return legal_san[first]
    if first in legal_uci:
        return legal_uci[first]

    for word in re.split(r"[\s,;.!?]+", text):
        word = word.strip("()[]{}\"'")
        if word in legal_san:
            return legal_san[word]
        if word in legal_uci:
            return legal_uci[word]

    for word in re.split(r"[\s,;.!?]+", text):
        word = word.strip("()[]{}\"'")
        if not word:
            continue
        try:
            return board.parse_san(word)
        except Exception:
            pass

    return None

# ── single game ───────────────────────────────────────────────────────────────

def play_game(
    model_id: str,
    model_name: str,
    client: anthropic.Anthropic,
    engine: chess.engine.SimpleEngine,
) -> tuple[chess.pgn.Game, str]:
    """Play one game: Claude (White) vs Stockfish (Black). Returns (pgn_game, result_str)."""
    board = chess.Board()
    game  = chess.pgn.Game()
    game.headers["Event"]  = "Claude vs Stockfish"
    game.headers["Date"]   = datetime.now().strftime("%Y.%m.%d")
    game.headers["White"]  = model_name
    game.headers["Black"]  = f"Stockfish (skill {STOCKFISH_SKILL})"
    game.headers["Result"] = "*"

    node       = game
    move_count = 0
    bad_moves  = 0

    print(f"\n{'='*60}")
    print(f"  {model_name}  (White)  vs  Stockfish  (Black)")
    print(f"{'='*60}")

    while not board.is_game_over() and move_count < MAX_MOVES:
        move_count += 1

        if board.turn == chess.WHITE:
            legal_san = [board.san(m) for m in board.legal_moves]
            chosen: chess.Move | None = None

            for attempt in range(MAX_RETRIES):
                try:
                    resp = client.messages.create(
                        model=model_id,
                        max_tokens=16000,
                        system=SYSTEM_PROMPT,
                        messages=[{"role": "user", "content": build_user_prompt(board, legal_san, attempt)}],
                    )
                    text_blocks = [b for b in resp.content if b.type == "text"]
                    raw = text_blocks[0].text.strip() if text_blocks else ""
                    chosen = extract_move(raw, board)

                    if chosen is not None:
                        break
                    else:
                        debug = [(b.type, repr(getattr(b, "text", "")[:40])) for b in resp.content]
                        print(f"    [attempt {attempt+1}] bad response: '{raw}' | stop={resp.stop_reason} | blocks={debug}")
                        bad_moves += 1

                except anthropic.RateLimitError:
                    print("    Rate limited — sleeping 15s…")
                    time.sleep(15)
                except Exception as e:
                    print(f"    API error: {e}")
                    time.sleep(2)

            if chosen is None:
                chosen = list(board.legal_moves)[0]
                print(f"    !! Falling back to first legal move: {board.san(chosen)}")

            san = board.san(chosen)
            print(f"  {move_count:>3}. {san:<10} (Claude)")
            node = node.add_variation(chosen)
            board.push(chosen)

        else:
            result = engine.play(board, chess.engine.Limit(time=STOCKFISH_TIME))
            sf_move = result.move
            san = board.san(sf_move)
            print(f"       {san:<10} (Stockfish)")
            node = node.add_variation(sf_move)
            board.push(sf_move)

    outcome = board.outcome()
    if outcome:
        result_str = outcome.result()
    elif move_count >= MAX_MOVES:
        result_str = "1/2-1/2"
    else:
        result_str = "*"

    game.headers["Result"] = result_str

    winner_map = {"1-0": f"{model_name} wins!", "0-1": "Stockfish wins!", "1/2-1/2": "Draw"}
    print(f"\n  Result: {result_str}  —  {winner_map.get(result_str, 'Incomplete')}")
    print(f"  Bad move attempts by model: {bad_moves}")

    return game, result_str

# ── main ──────────────────────────────────────────────────────────────────────

def main():
    global STOCKFISH_SKILL, STOCKFISH_TIME
    args = parse_args()
    STOCKFISH_SKILL = args.skill
    STOCKFISH_TIME  = args.move_time

    stockfish_path = args.stockfish or shutil.which("stockfish")
    if not stockfish_path:
        sys.exit("Stockfish not found on PATH. Install it (e.g. `brew install stockfish`) "
                 "or pass --stockfish /path/to/stockfish")

    models = MODELS
    if args.models:
        models = [(mid.strip(), mid.strip()) for mid in args.models.split(",")]

    client = anthropic.Anthropic(api_key=API_KEY)
    engine = chess.engine.SimpleEngine.popen_uci(stockfish_path)
    engine.configure({"Skill Level": STOCKFISH_SKILL})

    output_dir = args.output_dir
    os.makedirs(output_dir, exist_ok=True)

    results   = []
    all_games = []

    for model_id, model_name in models:
        game, result = play_game(model_id, model_name, client, engine)
        results.append((model_name, result))
        all_games.append(game)

        safe_name = model_name.replace(" ", "_")
        pgn_path  = os.path.join(output_dir, f"{safe_name}.pgn")
        with open(pgn_path, "w") as f:
            print(game, file=f)
        print(f"  Saved: {pgn_path}")

    engine.quit()

    combined_path = os.path.join(output_dir, "all_games.pgn")
    with open(combined_path, "w") as f:
        for g in all_games:
            print(g, file=f, end="\n\n")
    print(f"\nCombined PGN saved: {combined_path}")

    print("\n" + "="*60)
    print("  FINAL SUMMARY")
    print("="*60)
    print(f"  {'Model':<30}  Result")
    print(f"  {'-'*28}  {'------'}")

    claude_score    = 0.0
    stockfish_score = 0.0
    for model_name, result in results:
        label = {"1-0": "WIN", "0-1": "LOSS", "1/2-1/2": "DRAW"}.get(result, result)
        print(f"  {model_name:<30}  {label}")
        if result == "1-0":
            claude_score    += 1
        elif result == "1/2-1/2":
            claude_score    += 0.5
            stockfish_score += 0.5
        else:
            stockfish_score += 1

    print(f"\n  Total score  —  Claude models: {claude_score}  |  Stockfish: {stockfish_score}")
    print("="*60)
    print(f"\n  PGN files in: {output_dir}/")

if __name__ == "__main__":
    main()
