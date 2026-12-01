"""BandFade: a z-score band-fade scalper for the BTC scalp race.

Strategy (own design, written from scratch for this competition):
  * A rolling 12-bar mean / standard deviation band is kept over the 1-minute
    closes of CBBTC.  z = (close - mean) / std measures how stretched the
    price is against its own recent band.
  * CORE: the bot stays long most of the time so it rides the market's drift.
    When flat it buys with all its cash once the price is at or below its
    12-bar mean (z <= 0), or after 60 flat bars at the latest, so it never
    sits in cash while the market runs away.
  * FADE (the scalp): while long, when the price stretches to z >= +1.0 the
    bot sells a small ~$105 slice into the strength.  It buys the slice back
    when the price dips back to z <= -0.5, or after 10 bars at the latest, so
    the slice keeps cycling and the bot trades often while the core rides.
  * PROTECTION: a 4% trailing stop under the highest close seen since the
    core entry flattens the whole position; after a stop-out the bot waits
    30 bars before re-entering, so it does not churn the core in a crash.

Protocol: agent-fun/bars-replay/v1.  The harness sends one `hello` (universe,
capital, caps, fees, seed), then one `batch` per minute (the bar that just
closed, the fills of the previous batch's orders, the account), then `done`.
The bot answers every `batch` with exactly one reply echoing its seq and
carrying its orders.  Orders decided on a batch fill at the next bar's open,
one bar later, so every decision here uses only closes already seen.

Determinism: no wall clock, no network, no files outside the repo, no
randomness at all.  Every decision is a pure function of the bars received,
so two runs on the same data produce byte-identical replies.
"""

import math
import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy parameters (tuned on the frozen dev window offline) ---
BAND_BARS = 12          # rolling window for the mean/std band
CORE_ENTRY_Z = 0.0      # buy the core when price is at/below its band mean
CORE_ENTRY_TIMEOUT = 60  # ... or after this many flat bars, whichever first
SLICE_SELL_Z = 1.0      # sell a slice when price stretches this far above mean
SLICE_BUY_Z = -0.5      # buy the slice back when price dips back this far
SLICE_REBUY_BARS = 10   # ... or after this many bars, whichever first
SLICE_USD = 105         # target slice value in USDC (min buy is $100)
CORE_TRAIL_PCT = 0.04   # trailing stop: 4% below the peak close since entry
STOP_COOLDOWN_BARS = 30  # bars to wait after a stop-out before re-entering
MAX_SLIPPAGE_BPS = 300  # fills at the next open rarely move this far in 1 min


class BandFade:
    def __init__(self):
        self.closes = deque(maxlen=BAND_BARS)
        self.core_peak = None      # highest close seen since the core entry
        self.slice_out = False     # a faded slice is currently sold
        self.slice_wait = 0        # bars since the slice was sold
        self.flat_bars = 0         # bars spent flat (no position)
        self.cooldown = 0          # bars left before re-entry after a stop

    # -- band -------------------------------------------------------------
    def _zscore(self):
        """z of the latest close against the rolling band, or None."""
        if len(self.closes) < BAND_BARS:
            return None
        n = len(self.closes)
        mean = sum(self.closes) / n
        var = sum((c - mean) ** 2 for c in self.closes) / n
        std = math.sqrt(var)
        if std <= 0:
            return None
        return (self.closes[-1] - mean) / std

    # -- order helpers ----------------------------------------------------
    def _position_qty(self, state):
        holding = state.positions.get(SYMBOL)
        return holding.qty if holding else 0

    def _buy(self, state, notional_units):
        return [{"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": int(notional_units),
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    def _sell_qty(self, state, qty):
        return [{"side": "sell", "symbol": SYMBOL, "qty": int(qty),
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    # -- per-batch decision ------------------------------------------------
    def on_batch(self, state, batch):
        # Fold the new bar into the band (a batch may carry no CBBTC bar).
        for bar in batch.get("bars", []):
            if bar.get("symbol") == SYMBOL:
                self.closes.append(int(bar["c"]))

        if state.warming_up:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []

        z = self._zscore()
        qty = self._position_qty(state)
        orders = []

        if qty == 0:
            # --- flat: look for a core entry ------------------------------
            self.flat_bars += 1
            if self.cooldown > 0:
                self.cooldown -= 1
                return []
            if z is None:
                return []
            if z <= CORE_ENTRY_Z or self.flat_bars >= CORE_ENTRY_TIMEOUT:
                if state.cash >= 100_000_000:  # min notional $100
                    orders = self._buy(state, state.cash)
                    self.core_peak = close
                    self.flat_bars = 0
            return orders

        # --- long: track the peak for the trailing stop -------------------
        self.flat_bars = 0
        if self.core_peak is None or close > self.core_peak:
            self.core_peak = close

        # Buy the faded slice back: on a dip, or when its wait runs out.
        if self.slice_out:
            self.slice_wait += 1
            if (z is not None and z <= SLICE_BUY_Z) or self.slice_wait >= SLICE_REBUY_BARS:
                if state.cash >= 100_000_000:
                    spend = min(state.cash, SLICE_USD * 1_000_000)
                    orders = self._buy(state, spend)
                self.slice_out = False
                self.slice_wait = 0
                return orders

        # Trailing stop on the whole core position.
        if close <= self.core_peak * (1.0 - CORE_TRAIL_PCT):
            orders = self._sell_qty(state, qty)
            self.core_peak = None
            self.slice_out = False
            self.slice_wait = 0
            self.cooldown = STOP_COOLDOWN_BARS
            return orders

        # Fade a slice into strength (only one slice out at a time: while a
        # slice is out, the rebuy above is the only way back in).
        if not self.slice_out and z is not None and z >= SLICE_SELL_Z:
            value = state.value(SYMBOL, qty)  # position value, micro-USDC
            target = SLICE_USD * 1_000_000
            if value >= target + 100_000_000:  # keep at least $100 invested
                sell_qty = qty * target // value
                if sell_qty > 0:
                    orders = self._sell_qty(state, sell_qty)
                    self.slice_out = True
                    self.slice_wait = 0
        return orders


def main():
    bot = BandFade()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
