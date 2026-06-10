# Claude vs Stockfish

> **Work in progress.** This project is actively running experiments. Detailed results, analysis, and methodology will be updated as more data is collected.

## Motivation

Chess is almost entirely absent from post-training reinforcement learning pipelines for large language models. It is also a demanding test of **long-term planning** — you cannot win a chess game by optimising only the next token or the next move; you need to reason about consequences many moves ahead, manage competing objectives (material, king safety, piece activity), and adapt to an adversary.

This makes chess an unusually clean benchmark for probing whether the planning capabilities that emerge from pretraining and RLHF generalise to a structured, adversarial, long-horizon domain — one where the ground truth (Stockfish's evaluation) is unambiguous and the rules are fixed.

The core question: **how well do frontier Claude models play chess against a ~1800 ELO opponent, purely from natural-language prompting?**

## Two architectures

The project has two runners that probe the same question with different interaction models:

### 1. Stateless prompting (`chess_vs_stockfish.py`)

One fresh API call per move. The model sees the current FEN + legal move list and returns a single SAN move. No memory of its own previous reasoning.

### 2. Chat + tool use (`chess_chat.py`) — *new*

One **persistent conversation** for the whole game. The model holds a `play_move` tool; each call validates the move, pushes it to the board, has Stockfish auto-respond, and returns the updated state (FEN, legal moves, game-over flag) as the tool result. The game loops until the tool reports game over.

Why this matters:
- **Game memory** — the model carries its own plans and reasoning across moves instead of seeing each position cold.
- **Built-in illegal-move handling** — an illegal move returns an error + legal move list as the tool result, and the model self-corrects in-conversation (no regex-recovery parser needed).
- **Analyzable transcripts** — every thinking block, tool call, and board state is saved as JSON (`transcripts/`), so you can later trace *where* the model's evaluation diverged from reality.

## Setup

| Component | Detail |
|-----------|--------|
| Claude plays | **White** (moves first) |
| Opponent | Stockfish at skill level 10 (~1800 ELO), 0.1 s/move |
| Move format | Standard Algebraic Notation (SAN) via the Anthropic Messages API |
| Fallback | Stateless mode: up to 4 retry attempts. Chat mode: error fed back via tool result |
| Game cap | 150 moves (counted as draw) |

## Results so far

### Stateless prompting (2026-06-09) — 1 game per model

| Model | Result | Moves | Terminal event |
|-------|--------|-------|----------------|
| Claude Haiku 4.5 | LOSS (0-1) | 21 | Checkmate |
| Claude Sonnet 4 | LOSS (0-1) | 17 | Checkmate |
| Claude Opus 4 | LOSS (0-1) | 19 | Checkmate |

**Overall score — Claude models: 0 / Stockfish: 3**

> A stateless Fable 5 game was originally recorded here but has been **withdrawn**: API errors during the run triggered the forced-move fallback repeatedly, so the moves on the board were not all the model's own. A clean stateless Fable 5 game will be re-run for a fair comparison against chat mode.

### Chat + tool use (2026-06-10) — Fable 5

| Model | Result | Moves | Terminal event | Illegal move attempts |
|-------|--------|-------|----------------|----------------------|
| Claude Fable 5 | LOSS (0-1) | 35 | Checkmate | **0** |

Early observations from the chat-mode game:

- **Zero illegal moves** across all 35 moves — versus the stateless runner, which needed a lenient multi-pass parser and retry loop.
- **Notably longer survival than any stateless game** (35 moves vs 17–21), with a coherent opening (an English Attack formation against a Philidor) and a genuinely promising middlegame — Fable had a passed pawn one square from promotion on move 21.
- The loss traced to a single tactical blunder (`22.Bxh6??` allowing `Qh4+`), after which Stockfish converted cleanly, mating with the quiet `35...f6#`.
- 34 thinking blocks + 7 mid-game commentaries captured in the transcript for analysis.

All games are in [`games/`](games/) — load them in any PGN viewer (e.g. [Lichess board editor](https://lichess.org/paste)). The full chat-mode transcript (thinking + tool calls + board states) is in [`transcripts/`](transcripts/).

## Repository layout

```
claude-vs-stockfish/
├── chess_vs_stockfish.py   # Stateless runner — one API call per move, all models sequentially
├── chess_chat.py           # Chat-mode runner — persistent conversation + play_move tool
├── CONTRIBUTING.md         # How to extend the project
├── LICENSE                 # MIT
├── requirements.txt
├── games/                  # PGN output
│   ├── Claude_Haiku_4.5.pgn
│   ├── Claude_Opus_4.pgn
│   ├── Claude_Sonnet_4.pgn
│   └── Fable_5_chat_mode.pgn
├── transcripts/            # Chat-mode full transcripts (thinking + tool calls), JSON
│   └── fable_chat_transcript_20260610.json
└── experiments/
    └── chess_exp.py        # Early Stockfish self-play sanity check
```

## Running it yourself

**Prerequisites**
- Python 3.11+
- Stockfish installed (`brew install stockfish` on macOS)
- An Anthropic API key

```bash
git clone https://github.com/tejascavale/claude-vs-stockfish
cd claude-vs-stockfish
pip install -r requirements.txt

export ANTHROPIC_API_KEY="sk-ant-..."

# Stateless tournament (default roster of models)
python chess_vs_stockfish.py
python chess_vs_stockfish.py --models claude-haiku-4-5,claude-sonnet-4-6 --skill 5

# Chat-mode game (persistent conversation + tool use; defaults to Fable 5)
python chess_chat.py
python chess_chat.py --model claude-sonnet-4-6 --skill 5
```

Both runners take `--skill 0-20`, `--move-time`, `--stockfish /path/to/binary` (auto-detected from PATH by default), and `--output-dir`. Run with `--help` for everything.

PGN files are written to `games/`; chat-mode transcripts to `transcripts/`.

> **Note:** the API key is read exclusively from the `ANTHROPIC_API_KEY` environment variable — never hardcode keys in the scripts.

## Planned work

- [x] Prompting ablations: stateless single-move prompting vs persistent chat + tool use *(chat mode: 0 illegal moves, 2× longer game)*
- [ ] Multiple games per model (reduce variance)
- [ ] Sweep Stockfish skill levels (0 → 20)
- [ ] Deeper move-quality analysis (centipawn loss per move, from the chat transcripts)
- [ ] Thinking-block analysis: where does the model's evaluation diverge from Stockfish's?
- [ ] Chess960 variant (removes opening-book advantage)
- [ ] Compare against GPT-4o / Gemini under the same conditions

## Notes on methodology

**Stateless mode:** models are prompted with the current FEN and the full list of legal SAN moves, and asked to return exactly one move. A lenient multi-pass parser (exact SAN → exact UCI → first token → word scan → `parse_san`) recovers near-miss responses before falling back to a forced move. The fallback rate is logged per game.

**Chat mode:** a single conversation with a `play_move` tool, using adaptive thinking (`thinking: {type: "adaptive", display: "summarized"}`). Tool results carry the post-move FEN, Stockfish's reply, and the legal move list, so the model always reasons from ground truth while keeping its own prior reasoning in context. Illegal moves return a structured error through the tool result and the model retries in-conversation.

`max_tokens=16000` is set intentionally to accommodate extended thinking without truncation.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) — it covers setup, repo conventions, the transcript JSON format, and a table of extension points (new models, prompting ablations, move-quality analysis, Chess960, other engines).

## License

[MIT](LICENSE)
