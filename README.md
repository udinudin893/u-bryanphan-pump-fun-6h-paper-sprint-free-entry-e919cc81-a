[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/udinudin893/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81-a/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/udinudin893/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81-a/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

# Pump.fun 6h Paper Sprint — Momentum Breakout Bot

A deterministic paper-trading bot for the [Pump.fun 6h Paper Sprint](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
on make.fun. It trades 10 SOL of paper money on a 6-hour replay of pump.fun
bonding-curve events: no real funds, no shorts, no leverage.

## Strategy

Momentum breakout, built from first principles for bonding-curve launches:

1. **Buy early.** A fresh coin starts at its CreateEvent price. The first
   real trades are almost always buys and the price jumps fast (on the dev
   window: median +7% after the first trade, +14% after the second, +22%
   after the third). We buy **0.01 SOL** the first batch a coin has at
   least **1 SOL of real reserves** — the smallest stake the harness's
   1%-of-real-reserves size cap allows — while it trades above its launch
   price. One entry per mint: breadth matters more than doubling down.
2. **Scale in on proof.** If a position reaches **+20%** and the coin's
   real reserves support a 0.05 SOL order (>= 5 SOL real), we add
   **0.04 SOL**, bringing the stake to the intended ~0.05 SOL. Adds happen
   only on coins that already proved momentum.
3. **Exit with discipline.** Take profit at **+40%**, stop loss at **-25%**,
   both measured against the first lot's entry price. A position that does
   neither within **400 slots** is sold at market — stalled coins bleed, so
   we do not ride them to the end of the window.
4. **Risk limits.** At most 5 open positions (the harness cap), ~0.05 SOL
   max per coin, so no single coin can hurt the portfolio and drawdown
   stays far under the 50% guardrail.

## Why this should survive the final window

The final is scored on a **fresh** 6 hours of chain data collected after
the deadline, so nothing here is fitted to particular dev coins: the rules
are thresholds on launch-relative price moves and reserve size, not
memorised mints, and the entry signal (early buying pressure on a new
curve) is structural to how pump.fun launches trade. The guardrail
(>= 20 distinct mints with >= 0.01 SOL round trips) is met by breadth:
roughly 300 new coins appear per 6 hours and the bot enters most of the
ones that attract real volume.

## Backtest (dev window)

<!-- filled in after local grading -->

| Metric | Value |
| --- | --- |
| Net PnL (SOL) | _pending_ |
| Distinct mints traded | _pending_ |
| Fills | _pending_ |
| Max drawdown | _pending_ |
| Win rate | _pending_ |

Baseline for comparison: holding cash scores 0 SOL.

## Running it

The bot speaks the `agent-fun/replay/v2` protocol on stdin/stdout and is
graded by the kit's local grader:

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot <this-repo> --driver process
```

## Determinism

No clock, no environment, no unseeded randomness; integer arithmetic only.
Two executions produce byte-identical action logs, as the competition
requires.

## Layout

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bot.py` — the kit's protocol shim, copied verbatim.
- `BUILD-BRIEF.md` — the build brief for this entry.
- `LICENSE` — MIT.
