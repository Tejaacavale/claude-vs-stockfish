# Claude vs Stockfish

> **Work in progress.** This project is actively running experiments. Detailed results, analysis, and methodology will be updated as more data is collected.

## Motivation

Chess is almost entirely absent from post-training reinforcement learning pipelines for large language models. It is also a demanding test of **long-term planning** — you cannot win a chess game by optimising only the next token or the next move; you need to reason about consequences many moves ahead, manage competing objectives (material, king safety, piece activity), and adapt to an adversary.

This makes chess an unusually clean benchmark for probing whether the planning capabilities that emerge from pretraining and RLHF generalise to a structured, adversarial, long-horizon domain — one where the ground truth (Stockfish's evaluation) is unambiguous and the rules are fixed.

The core question: **how well do frontier Claude models play chess against a ~1800 ELO opponent, purely from natural-language prompting?**

## Setup

| Component | Detail |
|-----------|--------|
| Claude plays | **White** (moves first) |
| Opponent | Stockfish at skill level 10 (~1800 ELO), 0.1 s/move |
| Move format | Standard Algebraic Notation (SAN) via the Anthropic Messages API |
| Fallback | Up to 4 retry attempts if the model returns an illegal/unparseable move |
| Game cap | 150 moves (counted as draw) |

## Results so far (2026-06-09)

All games: 1 game per model, Claude as White, Stockfish as Black.

| Model | Result |
|-------|--------|
| Claude Haiku 4.5 | LOSS (0-1) |
| Claude Sonnet 4 | LOSS (0-1) |
| Claude Opus 4 | LOSS (0-1) |
| Claude Fable 5 | LOSS (0-1) |

**Overall score — Claude models: 0 / Stockfish: 4**

All games are in [`games/`](games/). You can load them in any PGN viewer (e.g. [Lichess board editor](https://lichess.org/paste)).

### Game lengths

| Model | Moves | Terminal event |
|-------|-------|----------------|
| Claude Haiku 4.5 | 21 | Checkmate |
| Claude Sonnet 4 | 17 | Checkmate |
| Claude Opus 4 | 19 | Checkmate |
| Claude Fable 5 | 17 | Checkmate |

## Repository layout

```
claude-vs-stockfish/
├── chess_vs_stockfish.py   # Main runner — plays all models sequentially
├── requirements.txt
├── games/                  # PGN output (one file per model + combined)
│   ├── all_games.pgn
│   ├── Claude_Fable_5.pgn
│   ├── Claude_Haiku_4.5.pgn
│   ├── Claude_Opus_4.pgn
│   └── Claude_Sonnet_4.pgn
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
python chess_vs_stockfish.py
```

PGN files will be written to `games/`.

To change which models are tested or adjust Stockfish difficulty, edit the `MODELS` list and `STOCKFISH_SKILL` constant at the top of `chess_vs_stockfish.py`.

## Planned work

- [ ] Multiple games per model (reduce variance)
- [ ] Sweep Stockfish skill levels (0 → 20)
- [ ] Deeper move-quality analysis (centipawn loss per model)
- [ ] Chess960 variant (removes opening-book advantage)
- [ ] Prompting ablations: CoT reasoning vs bare move output
- [ ] Compare against GPT-4o / Gemini under the same conditions

## Notes on methodology

Models are prompted with the current FEN and the full list of legal SAN moves. They are asked to return exactly one move from that list. A lenient multi-pass parser (exact SAN → exact UCI → first token → word scan → `parse_san`) recovers most near-miss responses before falling back to a forced move. The fallback rate is logged per game.

`max_tokens=16000` is set intentionally to accommodate extended thinking models without truncation.
