"""Momentum-breakout paper-trading bot for the Pump.fun 6h Paper Sprint
(make.fun competition u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81).

Strategy, written from first principles for bonding-curve launches:

* A fresh pump.fun coin starts at its CreateEvent price (virtual reserves
  30 SOL / ~1.073e15 tokens). The first real trades are almost always buys,
  and the price jumps fast (median +7% after the first trade, +14% after
  the second, +22% after the third on the dev window). Coins whose early
  tape keeps rising tend to keep running; coins that stall bleed back
  toward (and below) their launch price.
* So: buy EARLY, as soon as the harness lets us -- but only on a coin
  whose first two trades already show real demand: both buys, from two
  distinct buyers, for at least 1 SOL of buy volume. That 2-trade verdict
  is the sharpest early signal in the dev data: it lifts a coin's chance
  of running +25% from entry from ~25% (unfiltered) to ~53%, while a
  concentrated tape (one whale) almost never runs. Buys are capped at 1%
  of a coin's real SOL reserves per reply, so a 0.01 SOL buy needs >= 1
  SOL of real reserves -- typically reached on the very first trade. We
  buy 0.01 SOL the first batch a coin (a) passes the 2-trade verdict, (b)
  has >= 1 SOL real reserves, (c) trades above its launch price, and (d)
  still has a free position slot. One entry per mint: breadth (the
  guardrail needs >= 20 distinct mints with >= 0.01 SOL round trips)
  matters more than doubling down on one coin. We do NOT chase a coin
  already up more than 25% vs launch: a vertical spike is usually one
  whale's pump and reverts.
* Scale-in: on a coin that reaches +20% with >= 5 SOL real reserves, add
  0.04 SOL, bringing the stake to the intended ~0.05 SOL. The add only
  happens on a coin that already proved broad momentum. (A cheap top-up
  variant instead completes the stake within 60 slots while the price is
  still within +10% of entry -- see ADD_QUICK_SLOTS / ADD_QUICK_MAX_BPS.)
* Exits, measured against the FIRST lot's entry price (integer math, no
  floats): take profit at +25%, stop loss at -15%. A position that does
  neither within 200 slots is sold at market -- stalled coins bleed, so
  we do not ride them to the end of the window. The harness flattens
  anything still open at the end of the data, and closes positions on
  CompleteEvent, so no position can be left hanging by us.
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
MIN_REAL_RESERVES_ADD = 5_000_000_000    # 5 SOL real reserves to add 0.04.
MIN_ENTRY_RISE_BPS = 100                  # buy only above launch price +1%.
MAX_ENTRY_RISE_BPS = 2500                 # do not chase a coin already up
                                          # more than this vs launch (a
                                          # vertical spike usually reverts).
ADD_RISE_BPS = 2000                       # scale in only at +20% vs first lot.
ADD_QUICK_SLOTS = 0                       # ...or within this many slots of the
                                          # first lot, whatever the move (0 =
                                          # off): tops the stake up to ~0.05
                                          # SOL at near-entry price as soon
                                          # as the size cap allows it.
ADD_QUICK_MAX_BPS = 100000                # cheap top-up only while the price
                                          # is within this of the first lot.
TAKE_PROFIT_BPS = 2500                    # +25% vs first-lot entry price.
STOP_LOSS_BPS = -1500                     # -15% vs first-lot entry price.
TIME_EXIT_SLOTS = 200                     # sell a stalled position after
                                          # this many slots.
NARROW_STOP_LOSS_BPS = -1000             # -10%: narrow coins are dumped fast.
NARROW_EXIT_SLOTS = 100                  # ...or after this many slots.
UNKNOWN_EXIT_SLOTS = 200                 # no verdict yet after this long:
                                          # treat as narrow and exit.
BREADTH_MIN_BUYS = 2                      # breadth verdict on the first two
BREADTH_MIN_BUYERS = 2                    # trades: buys, distinct buyers,
BREADTH_MIN_BUY_VOL = 1_000_000_000      # buy volume (lamports).
BREADTH_TRADES = 2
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
        "early_buys",
        "early_buyers",
        "early_buy_vol",
        "breadth",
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
        self.early_buys = 0     # buys among the first BREADTH_TRADES trades
        self.early_buyers = set()  # distinct buyers among those buys
        self.early_buy_vol = 0  # buy volume (lamports) among those buys
        self.breadth = None     # None = verdict not in yet; True/False after


class Bot:
    def __init__(self, state):
        self.state = state
        self.coins = {}          # mint -> Coin, insertion order
        self.pending_buy = {}    # mint -> True while a buy is unfilled
        self.pending_sell = {}   # mint -> True while a sell is unfilled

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
                    # Entry price of the first lot from the position's
                    # average cost, which the account reports after the fill.
                    holding = self.state.positions.get(mint)
                    if holding is not None and holding.token_amount > 0:
                        coin.first_lot_vq = holding.cost_lamports
                        coin.first_lot_vt = holding.token_amount
                        coin.first_lot_slot = fill["slot"]
            else:
                self.pending_sell.pop(mint, None)
                if mint not in self.state.positions:
                    coin.done = True

    # -- events: track launches, trade counts, breadth --------------------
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
                if coin.trades <= BREADTH_TRADES:
                    if event["is_buy"]:
                        coin.early_buys += 1
                        coin.early_buyers.add(event["user"])
                        coin.early_buy_vol += int(event["sol_amount"])
                    if coin.trades == BREADTH_TRADES:
                        coin.breadth = (
                            coin.early_buys >= BREADTH_MIN_BUYS
                            and len(coin.early_buyers) >= BREADTH_MIN_BUYERS
                            and coin.early_buy_vol >= BREADTH_MIN_BUY_VOL
                        )
            elif kind == "CompleteEvent":
                coin = self.coins.get(mint)
                if coin is not None:
                    coin.done = True

    def exit_params(self, coin):
        """(take_profit_bps, stop_loss_bps, time_exit_slots) for this coin."""
        if coin.breadth is True:
            return TAKE_PROFIT_BPS, STOP_LOSS_BPS, TIME_EXIT_SLOTS
        if coin.breadth is False:
            return TAKE_PROFIT_BPS, NARROW_STOP_LOSS_BPS, NARROW_EXIT_SLOTS
        return TAKE_PROFIT_BPS, STOP_LOSS_BPS, UNKNOWN_EXIT_SLOTS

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
            tp, sl, exit_slots = self.exit_params(coin)
            exit_now = False
            if move >= tp or move <= sl:
                exit_now = True
            elif (
                coin.first_lot_slot >= 0
                and state.slot - coin.first_lot_slot >= exit_slots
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

        # 2) Scale-ins on proven broad winners (adding to an open position
        #    opens no new slot).
        for mint, holding in list(state.positions.items()):
            coin = self.coins.get(mint)
            if coin is None or coin.added or coin.done:
                continue
            if coin.breadth is not True:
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
                and move <= ADD_QUICK_MAX_BPS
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
            if coin.breadth is not True:
                continue  # selective entry: only coins that passed the
                          # 2-trade breadth verdict ever get bought.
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
