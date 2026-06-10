#!/usr/bin/env python3
"""
Fable 5 vs Stockfish — chat-based tool-use architecture.

Fable plays as White in a single persistent conversation.
It has access to a `play_move` tool. When called, the tool:
  1. Validates the move
  2. Pushes it to the board
  3. Has Stockfish respond
  4. Returns the new board state (or a game-over signal)

The full conversation — including thinking blocks — is saved as JSON
for later analysis.

Usage:
    export ANTHROPIC_API_KEY="sk-ant-..."
    python fable_chess_chat.py
"""

import os
import json
import re
import chess
import chess.engine
import chess.pgn
import anthropic
from datetime import datetime
from pathlib import Path

# ── config ────────────────────────────────────────────────────────────────────

API_KEY         = os.environ["ANTHROPIC_API_KEY"]
MODEL           = "claude-fable-5"
STOCKFISH_PATH  = "/opt/homebrew/bin/stockfish"
STOCKFISH_SKILL = 10       # 0-20; ~10 ≈ 1800 ELO
STOCKFISH_TIME  = 0.1      # seconds per move
MAX_MOVES       = 150
OUTPUT_DIR      = Path("games")

# ── system prompt ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are playing competitive chess as White against Stockfish.

Your job:
- Think carefully about each position.
- Use the `play_move` tool to submit your chosen move.
- The tool will tell you whether your move was accepted, what Stockfish played in response, and the updated board state.
- If your move is illegal, the tool returns an error and the list of legal moves — pick a legal one and try again.
- Play until the game ends (checkmate, stalemate, or draw). The tool will notify you when the game is over.

You have deep chess knowledge. Play the best move you can each turn.
"""

# ── tool definition ───────────────────────────────────────────────────────────

TOOLS = [
    {
        "name": "play_move",
        "description": (
            "Submit your chess move. Stockfish will automatically respond. "
            "Returns the new board state, Stockfish's reply, and a game-over "
            "signal when the game ends. If the move is illegal, returns an error "
            "with the list of legal moves — choose one and call again."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "move": {
                    "type": "string",
                    "description": (
                        "Your move in Standard Algebraic Notation (SAN) or UCI notation. "
                        "Examples: 'e4', 'Nf3', 'O-O', 'Rxe8+', 'e2e4'"
                    ),
                }
            },
            "required": ["move"],
        },
    }
]

# ── game state (shared between tool handler and main loop) ────────────────────

board    = chess.Board()
engine   = None   # set in main()
pgn_node = None   # set in main()
pgn_game = None   # set in main()
move_log = []     # list of {ply, white_san, black_san}

# ── tool handler ──────────────────────────────────────────────────────────────

def handle_play_move(move_str: str) -> dict:
    """Validate Fable's move, push it, have Stockfish respond, return state."""
    global board, pgn_node

    # --- parse Fable's move ---
    chosen = None
    legal_san = {board.san(m): m for m in board.legal_moves}
    legal_uci = {m.uci(): m       for m in board.legal_moves}

    # try SAN
    try:
        chosen = board.parse_san(move_str)
    except Exception:
        pass

    # try UCI
    if chosen is None:
        try:
            m = chess.Move.from_uci(move_str)
            if m in board.legal_moves:
                chosen = m
        except Exception:
            pass

    # try first token
    if chosen is None:
        first = move_str.split()[0].rstrip(".,!?") if move_str.split() else ""
        for candidate in [first] + list(re.split(r"[\s,;.!?]+", move_str)):
            candidate = candidate.strip("()[]{}\"'")
            if candidate in legal_san:
                chosen = legal_san[candidate]
                break
            if candidate in legal_uci:
                chosen = legal_uci[candidate]
                break
            try:
                chosen = board.parse_san(candidate)
                break
            except Exception:
                pass

    if chosen is None or chosen not in board.legal_moves:
        return {
            "error": f"'{move_str}' is not a legal move.",
            "legal_moves": sorted(legal_san.keys()),
            "position_fen": board.fen(),
            "move_number": board.fullmove_number,
        }

    # --- push Fable's move ---
    white_san = board.san(chosen)
    pgn_node  = pgn_node.add_variation(chosen)
    board.push(chosen)
    print(f"  {board.fullmove_number - 1:>3}. {white_san:<10} (Fable)")

    if board.is_game_over():
        outcome = board.outcome()
        pgn_game.headers["Result"] = outcome.result()
        return {
            "your_move": white_san,
            "stockfish_move": None,
            "game_over": True,
            "result": outcome.result(),
            "reason": outcome.termination.name,
        }

    # --- Stockfish responds ---
    sf_result = engine.play(board, chess.engine.Limit(time=STOCKFISH_TIME))
    black_san = board.san(sf_result.move)
    pgn_node  = pgn_node.add_variation(sf_result.move)
    board.push(sf_result.move)
    print(f"       {black_san:<10} (Stockfish)")

    move_log.append({"white": white_san, "black": black_san})

    if board.is_game_over():
        outcome = board.outcome()
        pgn_game.headers["Result"] = outcome.result()
        return {
            "your_move": white_san,
            "stockfish_move": black_san,
            "game_over": True,
            "result": outcome.result(),
            "reason": outcome.termination.name,
        }

    return {
        "your_move": white_san,
        "stockfish_move": black_san,
        "game_over": False,
        "position_fen": board.fen(),
        "legal_moves": sorted(board.san(m) for m in board.legal_moves),
        "move_number": board.fullmove_number,
        "fullmoves_played": len(move_log),
    }

# ── content serialiser (for JSON dump) ───────────────────────────────────────

def serialise_content(content) -> list:
    """Convert a list of Anthropic content blocks to plain dicts."""
    out = []
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    for block in content:
        if hasattr(block, "__dict__"):
            d = {k: v for k, v in block.__dict__.items() if not k.startswith("_")}
        elif isinstance(block, dict):
            d = block
        else:
            d = {"raw": str(block)}
        out.append(d)
    return out

# ── main ──────────────────────────────────────────────────────────────────────

def main():
    global board, engine, pgn_node, pgn_game

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    client = anthropic.Anthropic(api_key=API_KEY)

    # set up Stockfish
    engine = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
    engine.configure({"Skill Level": STOCKFISH_SKILL})

    # set up PGN
    pgn_game = chess.pgn.Game()
    pgn_game.headers.update({
        "Event": "Fable 5 vs Stockfish (chat mode)",
        "Date":  datetime.now().strftime("%Y.%m.%d"),
        "White": "Claude Fable 5",
        "Black": f"Stockfish (skill {STOCKFISH_SKILL})",
    })
    pgn_node = pgn_game

    print(f"\n{'='*60}")
    print(f"  Claude Fable 5 (White) vs Stockfish (Black)")
    print(f"  Stockfish skill: {STOCKFISH_SKILL}  |  Model: {MODEL}")
    print(f"{'='*60}\n")

    # ── conversation history ──
    messages = []
    messages.append({
        "role": "user",
        "content": (
            "The game has started. You are White. The board is in the starting position. "
            "Make your first move."
        ),
    })

    # transcript saved for analysis (mirrors message history but with raw blocks)
    transcript = []

    game_over  = False
    move_count = 0

    while not game_over and move_count < MAX_MOVES:
        response = client.messages.create(
            model=MODEL,
            max_tokens=16000,
            thinking={"type": "adaptive", "display": "summarized"},
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
        )

        # append assistant turn (preserves thinking blocks, tool_use blocks, etc.)
        messages.append({"role": "assistant", "content": response.content})
        transcript.append({
            "role": "assistant",
            "stop_reason": response.stop_reason,
            "content": serialise_content(response.content),
        })

        if response.stop_reason == "end_turn":
            # Fable finished without calling a tool — likely acknowledged game over
            break

        if response.stop_reason == "tool_use":
            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                if block.name != "play_move":
                    continue

                move_count += 1
                result = handle_play_move(block.input.get("move", ""))

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(result),
                })

                if result.get("game_over"):
                    game_over = True
                    outcome_str = result.get("result", "*")
                    reason      = result.get("reason", "")
                    winner_map  = {
                        "1-0": "Fable wins!",
                        "0-1": "Stockfish wins!",
                        "1/2-1/2": "Draw",
                    }
                    print(f"\n  Result: {outcome_str}  —  {winner_map.get(outcome_str, '?')}  ({reason})")

            # feed tool results back
            messages.append({"role": "user", "content": tool_results})
            transcript.append({
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": r["tool_use_id"],
                     "content": r["content"]}
                    for r in tool_results
                ],
            })

            if game_over:
                # one final turn so Fable can comment on the result
                final = client.messages.create(
                    model=MODEL,
                    max_tokens=512,
                    system=SYSTEM_PROMPT,
                    messages=messages,
                )
                messages.append({"role": "assistant", "content": final.content})
                transcript.append({
                    "role": "assistant",
                    "stop_reason": final.stop_reason,
                    "content": serialise_content(final.content),
                })
                # print Fable's final comment
                for block in final.content:
                    if hasattr(block, "type") and block.type == "text":
                        print(f"\n  Fable: {block.text}\n")
                break

    engine.quit()

    # ── save outputs ──
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    # PGN
    pgn_path = OUTPUT_DIR / f"fable_chat_{ts}.pgn"
    with open(pgn_path, "w") as f:
        print(pgn_game, file=f)
    print(f"  PGN saved:        {pgn_path}")

    # full transcript JSON (thinking blocks + tool calls + tool results)
    transcript_path = OUTPUT_DIR / f"fable_chat_transcript_{ts}.json"
    with open(transcript_path, "w") as f:
        json.dump({
            "model": MODEL,
            "stockfish_skill": STOCKFISH_SKILL,
            "result": pgn_game.headers.get("Result", "*"),
            "total_halfmoves": move_count,
            "move_log": move_log,
            "transcript": transcript,
        }, f, indent=2, default=str)
    print(f"  Transcript saved: {transcript_path}")

    print(f"\n  Total moves played: {len(move_log)}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
