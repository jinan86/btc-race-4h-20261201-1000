# BandFade — BTC scalp race bot

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/jinan86/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/jinan86/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A trading bot for the [BTC scalp race on 1-minute bars](https://make.fun/bounty/btc-race-4h-20261201-1000) (make.fun, $100 in USDC on Solana). It trades Coinbase Wrapped BTC (cbBTC) against USDC with $1,000 of paper money, one 1-minute bar at a time, answering every `batch` with `orders` under the `agent-fun/bars-replay/v1` protocol.

## Strategy: z-score band fade over a persistent long core

The bot keeps a rolling 12-bar mean/standard-deviation band over the 1-minute closes and measures `z = (close − mean) / std`:

- **Core (rides the drift).** When flat, it buys with all its cash once the price is at or below its 12-bar mean (`z ≤ 0`), or after 60 flat bars at the latest, so it never sits in cash while the market runs away. It stays long most of the time.
- **Fade (the scalp).** While long, when the price stretches to `z ≥ +1.0` it sells a small ~$105 slice into the strength, then buys the slice back when the price dips to `z ≤ −0.5` or after 10 bars. The slice keeps cycling, so the bot trades often while the core rides.
- **Protection.** A 4% trailing stop under the highest close since the core entry flattens the whole position, with a 30-bar cooldown before re-entering, so the core is not churned in a crash.

Every order fills at the next bar's open (one-bar latency), pays 4 bps fee + 2 bps slippage + pool price impact, and carries `max_slippage_bps = 300`. The bot is fully deterministic: no wall clock, no network, no randomness — every decision is a pure function of the bars received.

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's protocol shim, copied byte-for-byte

## Local grade

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

## License

MIT
