#!/usr/bin/env python3
"""
Claude vs Stockfish — chat-based tool-use architecture.

The model plays White in a single persistent conversation.
It has access to a `play_move` tool. When called, the tool:
  1. Validates the move
  2. Pushes it to the board
  3. Has Stockfish respond
  4. Returns the new board state (or a game-over signal)

The full conversation — including thinking blocks — is saved as JSON
for later analysis.

Usage:
    export ANTHROPIC_API_KEY="sk-ant-..."
    python chess_chat.py                                  # defaults: Fable 5, skill 10
    python chess_chat.py --model claude-sonnet-4-6 --skill 5
    python chess_chat.py --help
"""

import argparse
import json
import re
import shutil
import sys
import chess
import chess.engine
import chess.pgn
import anthropic
from datetime import datetime
from pathlib import Path

# ── CLI ───────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Claude (chat + tool use) vs Stockfish")
    p.add_argument("--model", default="claude-fable-5",
                   help="Anthropic model ID (default: claude-fable-5)")
    p.add_argument("--skill", type=int, default=10,
                   help="Stockfish skill level 0-20, ~10 ≈ 1800 ELO (default: 10)")
    p.add_argument("--move-time", type=float, default=0.1,
                   help="Stockfish seconds per move (default: 0.1)")
    p.add_argument("--max-moves", type=int, default=150,
                   help="Half-move safety cap (default: 150)")
    p.add_argument("--stockfish", default=None,
                   help="Path to stockfish binary (default: auto-detect on PATH)")
    p.add_argument("--output-dir", default="games",
                   help="Directory for PGN output (default: games/)")
    p.add_argument("--transcript-dir", default="transcripts",
                   help="Directory for transcript JSON output (default: transcripts/)")
    p.add_argument("--no-thinking", action="store_true",
                   help="Omit the thinking parameter (for models without adaptive thinking)")
    return p.parse_args()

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

# ── move parsing ──────────────────────────────────────────────────────────────

def parse_move(board: chess.Board, move_str: str) -> chess.Move | None:
    """Parse a SAN/UCI move string against the current board. None if illegal."""
    legal_san = {board.san(m): m for m in board.legal_moves}
    legal_uci = {m.uci(): m       for m in board.legal_moves}

    try:
        return board.parse_san(move_str)
    except Exception:
        pass

    try:
        m = chess.Move.from_uci(move_str)
        if m in board.legal_moves:
            return m
    except Exception:
        pass

    for candidate in re.split(r"[\s,;.!?]+", move_str):
        candidate = candidate.strip("()[]{}\"'")
        if not candidate:
            continue
        if candidate in legal_san:
            return legal_san[candidate]
        if candidate in legal_uci:
            return legal_uci[candidate]
        try:
            return board.parse_san(candidate)
        except Exception:
            pass

    return None

# ── game session ──────────────────────────────────────────────────────────────

class GameSession:
    """Holds board, engine, and PGN state; implements the play_move tool."""

    def __init__(self, engine: chess.engine.SimpleEngine, model_name: str,
                 skill: int, move_time: float):
        self.board     = chess.Board()
        self.engine    = engine
        self.move_time = move_time
        self.move_log  = []

        self.pgn_game = chess.pgn.Game()
        self.pgn_game.headers.update({
            "Event": "Claude vs Stockfish (chat mode)",
            "Date":  datetime.now().strftime("%Y.%m.%d"),
            "White": model_name,
            "Black": f"Stockfish (skill {skill})",
        })
        self.pgn_node = self.pgn_game

    def play_move(self, move_str: str) -> dict:
        """Validate the model's move, push it, have Stockfish respond."""
        chosen = parse_move(self.board, move_str)

        if chosen is None or chosen not in self.board.legal_moves:
            return {
                "error": f"'{move_str}' is not a legal move.",
                "legal_moves": sorted(self.board.san(m) for m in self.board.legal_moves),
                "position_fen": self.board.fen(),
                "move_number": self.board.fullmove_number,
            }

        white_san = self.board.san(chosen)
        self.pgn_node = self.pgn_node.add_variation(chosen)
        self.board.push(chosen)
        print(f"  {self.board.fullmove_number:>3}. {white_san:<10} (Claude)")

        if self.board.is_game_over():
            return self._game_over_payload(white_san, None)

        sf_result = self.engine.play(self.board, chess.engine.Limit(time=self.move_time))
        black_san = self.board.san(sf_result.move)
        self.pgn_node = self.pgn_node.add_variation(sf_result.move)
        self.board.push(sf_result.move)
        print(f"       {black_san:<10} (Stockfish)")

        self.move_log.append({"white": white_san, "black": black_san})

        if self.board.is_game_over():
            return self._game_over_payload(white_san, black_san)

        return {
            "your_move": white_san,
            "stockfish_move": black_san,
            "game_over": False,
            "position_fen": self.board.fen(),
            "legal_moves": sorted(self.board.san(m) for m in self.board.legal_moves),
            "move_number": self.board.fullmove_number,
            "fullmoves_played": len(self.move_log),
        }

    def _game_over_payload(self, white_san: str, black_san: str | None) -> dict:
        outcome = self.board.outcome()
        self.pgn_game.headers["Result"] = outcome.result()
        return {
            "your_move": white_san,
            "stockfish_move": black_san,
            "game_over": True,
            "result": outcome.result(),
            "reason": outcome.termination.name,
        }

# ── content serialiser (for JSON dump) ───────────────────────────────────────

def serialise_content(content) -> list:
    """Convert a list of Anthropic content blocks to plain dicts."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    out = []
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
    args = parse_args()

    stockfish_path = args.stockfish or shutil.which("stockfish")
    if not stockfish_path:
        sys.exit("Stockfish not found on PATH. Install it (e.g. `brew install stockfish`) "
                 "or pass --stockfish /path/to/stockfish")

    output_dir     = Path(args.output_dir)
    transcript_dir = Path(args.transcript_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    transcript_dir.mkdir(parents=True, exist_ok=True)

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from env
    engine = chess.engine.SimpleEngine.popen_uci(stockfish_path)
    engine.configure({"Skill Level": args.skill})

    session = GameSession(engine, args.model, args.skill, args.move_time)

    print(f"\n{'='*60}")
    print(f"  {args.model} (White) vs Stockfish (Black)")
    print(f"  Stockfish skill: {args.skill}")
    print(f"{'='*60}\n")

    request_kwargs = dict(
        model=args.model,
        max_tokens=16000,
        system=SYSTEM_PROMPT,
        tools=TOOLS,
    )
    if not args.no_thinking:
        request_kwargs["thinking"] = {"type": "adaptive", "display": "summarized"}

    messages = [{
        "role": "user",
        "content": (
            "The game has started. You are White. The board is in the starting position. "
            "Make your first move."
        ),
    }]
    transcript = []

    game_over  = False
    move_count = 0

    while not game_over and move_count < args.max_moves:
        response = client.messages.create(messages=messages, **request_kwargs)

        messages.append({"role": "assistant", "content": response.content})
        transcript.append({
            "role": "assistant",
            "stop_reason": response.stop_reason,
            "content": serialise_content(response.content),
        })

        if response.stop_reason == "end_turn":
            break

        if response.stop_reason == "tool_use":
            tool_results = []
            for block in response.content:
                if block.type != "tool_use" or block.name != "play_move":
                    continue

                move_count += 1
                result = session.play_move(block.input.get("move", ""))

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(result),
                })

                if result.get("game_over"):
                    game_over   = True
                    outcome_str = result.get("result", "*")
                    reason      = result.get("reason", "")
                    winner_map  = {
                        "1-0": "Claude wins!",
                        "0-1": "Stockfish wins!",
                        "1/2-1/2": "Draw",
                    }
                    print(f"\n  Result: {outcome_str}  —  {winner_map.get(outcome_str, '?')}  ({reason})")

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
                # one final turn so the model can comment on the result
                final = client.messages.create(
                    model=args.model,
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
                for block in final.content:
                    if getattr(block, "type", None) == "text":
                        print(f"\n  Claude: {block.text}\n")
                break

    engine.quit()

    # ── save outputs ──
    ts        = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = args.model.replace("/", "_")

    pgn_path = output_dir / f"{safe_name}_chat_{ts}.pgn"
    with open(pgn_path, "w") as f:
        print(session.pgn_game, file=f)
    print(f"  PGN saved:        {pgn_path}")

    transcript_path = transcript_dir / f"{safe_name}_chat_transcript_{ts}.json"
    with open(transcript_path, "w") as f:
        json.dump({
            "model": args.model,
            "stockfish_skill": args.skill,
            "result": session.pgn_game.headers.get("Result", "*"),
            "total_halfmoves": move_count,
            "move_log": session.move_log,
            "transcript": transcript,
        }, f, indent=2, default=str)
    print(f"  Transcript saved: {transcript_path}")

    print(f"\n  Total moves played: {len(session.move_log)}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
