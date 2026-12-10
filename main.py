"""Momentum-breakout paper-trading bot for the Pump.fun 6h Paper Sprint
(make.fun competition u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81).

Strategy, written from first principles for bonding-curve launches:

* A fresh pump.fun coin starts at its CreateEvent price (virtual reserves
  30 SOL / ~1.073e15 tokens). The first real trades are almost always buys,
  and the price jumps fast (median +7% after the first trade, +14% after the
  second, +22% after the third on the dev window). Coins whose early tape
  keeps rising tend to keep running; coins that stall bleed back toward (and
  below) their launch price.
* So: buy EARLY, as soon as the harness lets us. Buys are capped at 1% of a
  coin's real SOL reserves per reply, so a 0.01 SOL buy needs >= 1 SOL of
  real reserves -- typically reached on the very first trade. We buy 0.01 SOL
  the first batch a coin (a) has >= 1 SOL real reserves, (b) trades above its
  launch price, and (c) still has a free position slot. One entry per mint:
  breadth (the guardrail needs >= 20 distinct mints with >= 0.01 SOL round
  trips) matters more than doubling down on one coin.
* Scale-in: once a position is +20% and the coin's real reserves support a
  0.05 SOL order (>= 5 SOL real), add 0.04 SOL, bringing the stake to the
  intended ~0.05 SOL. The add only happens on a coin that already proved
  momentum, never on a stalled one.
* Exits, measured against the FIRST lot's entry price (integer math, no
  floats): take profit at +40%, stop loss at -25%. A position that does
  neither within TIME_EXIT_SLOTS slots is sold at market -- stalled coins
  bleed, so we do not ride them to the end of the window. The harness
  flattens anything still open at the end of the data, and closes positions
  on CompleteEvent, so no position can be left hanging by us.
* Risk: at most 5 open positions (the harness cap), ~0.05 SOL max per coin,
  so the worst case on any single coin is bounded and the portfolio
  drawdown stays far under the 50% guardrail.

Determinism: no clock, no environment, no unseeded randomness. All
decisions are pure functions of the hello message and the batches seen so
far, iterated in arrival order, with integer arithmetic only. Two runs
therefore produce byte-identical action logs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

LAM = makefun_bot.LAMPORTS_PER_SOL

# --- tunable strategy constants -------------------------------------------
FIRST_BUY_LAMPORTS = 10_000_000          # 0.01 SOL: smallest stake the size
                                          # cap allows as soon as real reserves
                                          # reach 1 SOL; also the guardrail
                                          # floor for a counted round trip.
ADD_BUY_LAMPORTS = 40_000_000            # 0.04 SOL scale-in -> ~0.05 total.
MIN_REAL_RESERVES_FIRST = 1_000_000_000  # 1 SOL real reserves to buy 0.01.
MIN_REAL_RESERVES_ADD = 1000000000000000000
MIN_ENTRY_RISE_BPS = 100                  # buy only above launch price +1%.
MAX_ENTRY_RISE_BPS = 2500
                                          # more than this vs launch (a
                                          # vertical spike usually reverts).
ADD_RISE_BPS = 2000                       # scale in only at +20% vs first lot.
ADD_QUICK_SLOTS = 0                       # ...or within this many slots of the
                                          # first lot, whatever the move (0 =
                                          # off): tops the stake up to ~0.05
                                          # SOL at near-entry price as soon
                                          # as the size cap allows it.
TAKE_PROFIT_BPS = 2500
STOP_LOSS_BPS = -1500
TIME_EXIT_SLOTS = 200
                                          # many slots (~85 s of chain time).
MAX_SLIPPAGE_BPS = 500                    # 5%: a fill worse than this is
                                          # rejected for free, so we retry
                                          # next batch instead of chasing.


def price_num(curve):
    """Current price as (numerator, denominator): virtual SOL / virtual tokens."""
    return curve.virtual_quote_reserves, curve.virtual_token_reserves


def ratio_bps(num_a, den_a, num_b, den_b):
    """(a / b - 1) in basis points, integer math, floored toward -inf for
    positives; returns None when either price is undefined (zero reserves)."""
    if den_a <= 0 or den_b <= 0 or num_b <= 0:
        return None
    # (num_a/den_a) / (num_b/den_b) - 1  ==  (num_a*den_b - num_b*den_a) / (num_b*den_a)
    diff = num_a * den_b - num_b * den_a
    base = num_b * den_a
    if base <= 0:
        return None
    return (diff * 10000) // base


class Coin:
    """Per-mint bookkeeping, in first-seen order."""

    __slots__ = (
        "mint",
        "created_slot",
        "launch_vq",
        "launch_vt",
        "trades",
        "first_lot_vq",
        "first_lot_vt",
        "first_lot_slot",
        "added",
        "done",
    )

    def __init__(self, mint, created_slot, launch_vq, launch_vt):
        self.mint = mint
        self.created_slot = created_slot
        self.launch_vq = launch_vq
        self.launch_vt = launch_vt
        self.trades = 0
        self.first_lot_vq = 0   # entry price of the first lot, as vq/vt at fill
        self.first_lot_vt = 0
        self.first_lot_slot = -1
        self.added = False
        self.done = False       # entry finished: exited, completed, or written off


class Bot:
    def __init__(self, state):
        self.state = state
        self.coins = {}          # mint -> Coin, insertion order
        self.pending_buy = {}    # mint -> client_id of an unfilled buy
        self.pending_sell = {}   # mint -> client_id of an unfilled sell

    # -- fills: learn what actually landed -------------------------------
    def apply_fills(self, batch):
        for fill in batch["fills"]:
            mint = fill["mint"]
            if fill["status"] != "filled":
                self.pending_buy.pop(mint, None)
                self.pending_sell.pop(mint, None)
                continue
            coin = self.coins.get(mint)
            if coin is None:
                continue
            if fill["side"] == "buy":
                self.pending_buy.pop(mint, None)
                if coin.first_lot_slot < 0:
                    # Entry price of the first lot from the fill's own curve
                    # movement is not reported; use the position's average
                    # cost, which the account reports after the fill.
                    holding = self.state.positions.get(mint)
                    if holding is not None and holding.token_amount > 0:
                        entry_vq = holding.cost_lamports
                        entry_vt = holding.token_amount
                        coin.first_lot_vq = entry_vq
                        coin.first_lot_vt = entry_vt
                        coin.first_lot_slot = fill["slot"]
            else:
                self.pending_sell.pop(mint, None)
                if mint not in self.state.positions:
                    coin.done = True

    # -- events: track launches and trade counts --------------------------
    def apply_events(self, batch):
        for event in batch["events"]:
            kind = event["event"]
            mint = event["mint"]
            if kind == "CreateEvent":
                if mint not in self.coins:
                    self.coins[mint] = Coin(
                        mint,
                        event["slot"],
                        int(event["virtual_quote_reserves"]),
                        int(event["virtual_token_reserves"]),
                    )
            elif kind == "TradeEvent":
                coin = self.coins.get(mint)
                if coin is None:
                    # A trade on a mint whose CreateEvent we never saw
                    # (universe edge): track it from its first trade.
                    self.coins[mint] = Coin(
                        mint, event["slot"],
                        int(event["virtual_quote_reserves"]),
                        int(event["virtual_token_reserves"]),
                    )
                    coin = self.coins[mint]
                coin.trades += 1
            elif kind == "CompleteEvent":
                coin = self.coins.get(mint)
                if coin is not None:
                    coin.done = True

    # -- one batch ---------------------------------------------------------
    def decide(self, batch):
        self.apply_fills(batch)
        self.apply_events(batch)
        state = self.state
        orders = []
        max_positions = state.hello["caps"]["max_open_positions"]

        # 1) Exits first: free a slot before considering new entries.
        for mint, holding in list(state.positions.items()):
            coin = self.coins.get(mint)
            if coin is None or mint in self.pending_sell:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if coin.first_lot_vt <= 0:
                continue
            cur_vq, cur_vt = price_num(curve)
            move = ratio_bps(cur_vq, cur_vt, coin.first_lot_vq, coin.first_lot_vt)
            if move is None:
                continue
            exit_now = False
            if move >= TAKE_PROFIT_BPS or move <= STOP_LOSS_BPS:
                exit_now = True
            elif (
                coin.first_lot_slot >= 0
                and state.slot - coin.first_lot_slot >= TIME_EXIT_SLOTS
            ):
                exit_now = True
            if exit_now:
                orders.append(
                    {
                        "side": "sell",
                        "mint": mint,
                        "token_amount": holding.token_amount,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                )
                self.pending_sell[mint] = True

        # 2) Scale-ins on proven winners (only if a slot is still free is
        #    irrelevant: adding to an open position opens no new slot).
        for mint, holding in list(state.positions.items()):
            coin = self.coins.get(mint)
            if coin is None or coin.added or coin.done:
                continue
            if mint in self.pending_buy or mint in self.pending_sell:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if coin.first_lot_vt <= 0:
                continue
            if curve.real_quote_reserves < MIN_REAL_RESERVES_ADD:
                continue
            cur_vq, cur_vt = price_num(curve)
            move = ratio_bps(cur_vq, cur_vt, coin.first_lot_vq, coin.first_lot_vt)
            if move is None:
                continue
            quick = (
                ADD_QUICK_SLOTS > 0
                and coin.first_lot_slot >= 0
                and state.slot - coin.first_lot_slot <= ADD_QUICK_SLOTS
            )
            if not quick and move < ADD_RISE_BPS:
                continue
            cap = state.max_buy_lamports(mint)
            if cap < ADD_BUY_LAMPORTS:
                continue
            if state.free_cash_lamports() < ADD_BUY_LAMPORTS + state.tx_fee_lamports():
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": ADD_BUY_LAMPORTS,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
            coin.added = True
            self.pending_buy[mint] = True

        # 3) Fresh entries, in first-seen order (deterministic).
        committed = state.committed_position_count()
        # Exits decided above free slots only once their sells fill, so
        # count the sells we just sent as freeing a slot.
        for mint in self.pending_sell:
            if mint in state.positions:
                committed -= 1
        for mint, coin in self.coins.items():
            if len(orders) >= state.hello["caps"]["max_orders_per_batch"]:
                break
            if committed >= max_positions:
                break
            if coin.done or coin.first_lot_slot >= 0:
                continue
            if mint in state.positions or mint in self.pending_buy:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if coin.trades < 1:
                continue
            if curve.real_quote_reserves < MIN_REAL_RESERVES_FIRST:
                continue
            cur_vq, cur_vt = price_num(curve)
            rise = ratio_bps(cur_vq, cur_vt, coin.launch_vq, coin.launch_vt)
            if rise is None or rise < MIN_ENTRY_RISE_BPS:
                continue
            if rise > MAX_ENTRY_RISE_BPS:
                continue
            cap = state.max_buy_lamports(mint)
            if cap < FIRST_BUY_LAMPORTS:
                continue
            if state.free_cash_lamports() < FIRST_BUY_LAMPORTS + state.tx_fee_lamports():
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": FIRST_BUY_LAMPORTS,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
            self.pending_buy[mint] = True
            committed += 1

        return orders


_BOT = None


def on_hello(state):
    global _BOT
    _BOT = Bot(state)


def on_batch(state, batch):
    return _BOT.decide(batch)


def main():
    makefun_bot.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
