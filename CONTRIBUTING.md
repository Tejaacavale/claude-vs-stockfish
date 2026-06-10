# Contributing

Contributions are welcome — new experiments, analysis tooling, prompting ablations, or runs against other engines/models.

## Setup

```bash
git clone https://github.com/Tejaacavale/claude-vs-stockfish
cd claude-vs-stockfish
pip install -r requirements.txt
# Install Stockfish: brew install stockfish (macOS) / apt install stockfish (Debian/Ubuntu)
export ANTHROPIC_API_KEY="sk-ant-..."
```

Verify the engine integration with the sanity check:

```bash
python experiments/chess_exp.py
```

## Repository conventions

- **Never commit API keys.** Keys are read exclusively from the `ANTHROPIC_API_KEY` environment variable. PRs containing anything matching `sk-ant-api` will be rejected.
- **Game artifacts**: PGNs go in `games/`, chat-mode transcripts in `transcripts/`. Both are committed — they *are* the results of the project.
- **Don't overwrite existing PGNs/transcripts**: output filenames are timestamped for that reason. If a run is invalidated (API failures triggering fallback moves, crashes mid-game), don't commit it — or document the withdrawal in the README as was done for the original stateless Fable 5 game.

## Adding a new experiment

The easiest extension points:

| Idea | Where to start |
|------|----------------|
| New model in the tournament | `python chess_vs_stockfish.py --models <id1>,<id2>` or edit the `MODELS` roster |
| Different difficulty | `--skill 0`–`20` on either runner |
| Chat mode for another model | `python chess_chat.py --model <id>` (use `--no-thinking` for models without adaptive thinking) |
| New prompting strategy | Copy `chess_chat.py`, change `SYSTEM_PROMPT` / `TOOLS`; keep the `GameSession` class as-is |
| Move-quality analysis | Parse `transcripts/*.json` — each entry has the model's thinking blocks, the tool call, and the resulting board FEN, so you can re-evaluate each position with Stockfish and compute centipawn loss per move |
| Chess960 / other variants | `GameSession.__init__` is the only place the start position is set (`chess.Board()`) |

## Transcript format

Chat-mode transcripts (`transcripts/*.json`) have this shape:

```json
{
  "model": "claude-fable-5",
  "stockfish_skill": 10,
  "result": "0-1",
  "total_halfmoves": 35,
  "move_log": [{"white": "e4", "black": "e5"}, ...],
  "transcript": [
    {"role": "assistant", "stop_reason": "tool_use", "content": [
      {"type": "thinking", "thinking": "..."},
      {"type": "tool_use", "name": "play_move", "input": {"move": "e4"}, "id": "..."}
    ]},
    {"role": "user", "content": [
      {"type": "tool_result", "tool_use_id": "...", "content": "{\"your_move\": \"e4\", ...}"}
    ]}
  ]
}
```

## Pull requests

Keep PRs focused (one experiment or change per PR), include the resulting PGN/transcript if your change produced games, and update the README results tables if your run adds data points.
