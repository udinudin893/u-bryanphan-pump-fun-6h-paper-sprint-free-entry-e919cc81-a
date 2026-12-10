# Build brief — Pump.fun 6h Paper Sprint (builder A)

- Competition: `u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81`
  ("Pump.fun 6h Paper Sprint", pot $2, free entry).
  Bounty page: https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81
- Deadline: 11 Dec 2026 18:25 UTC. Final scored on a FRESH 6h window
  collected after the deadline, so the strategy must be robust, not fitted
  to the dev window.
- Entrant: make.fun @udinudin893; entry wallet
  `3D189efmGgTWxjh8QSpDaLuDsLjSBNMKopTteFyvcPyd`.
- Protocol: agent-fun/replay/v2. Bot is `main.py` (Python 3.13 stdlib only)
  speaking NDJSON on stdin/stdout through the vendored `vendor/makefun_bot.py`
  shim (copied verbatim from the kit's `sdk/python/makefun_bot.py`).
- Capital 10 SOL, max 5 open positions, no shorts/leverage. Buys capped at
  1% of a coin's real SOL reserves per reply; orders resolve 2 slots after
  the decision batch; fees 95 bps protocol + 30 bps creator + 105,000
  lamports tx fee per order; ~2% of orders fail as seeded failed txs.
- Guardrails to qualify for a prize: round trip >= 0.01 SOL on >= 20
  distinct mints, max drawdown <= 50%, net PnL > 0 SOL after all fees.
- Strategy (momentum breakout, from first principles): buy a new coin as
  soon as its real reserves allow a 0.01 SOL order (>= 1 SOL real, usually
  on the first trade) while it trades above its launch price; scale in
  +0.04 SOL at +20% once real reserves reach 5 SOL; take profit +40%,
  stop loss -25% vs the first lot's entry price; sell stalled positions
  after 400 slots. One entry per mint, max 5 open.
- Determinism: no clock/env/unseeded random; integer math only. Two runs
  produce byte-identical action logs.
- Authorship: written from the brief + protocol schema + SDK shim only.
  The kit's `baselines/` and `pilot/` folders were NOT read.
- Backtest: see README.md (dev-window numbers from the kit's local grader).
- This builder does NOT submit; the parent agent bundles + submits.
