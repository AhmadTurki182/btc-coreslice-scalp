# CoreSlice Momentum — BTC scalp race bot

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/AhmadTurki182/btc-coreslice-scalp/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/AhmadTurki182/btc-coreslice-scalp/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

**CoreSlice Momentum** — a trading bot for make.fun's [BTC scalp race on 1-minute bars](https://make.fun/bounty/btc-race-4h-20261201-1000) ($100 pot, 50 paid places). It trades Coinbase Wrapped BTC (cbBTC) against USDC on 1-minute bars with $1,000 of paper money, ranked by net PnL on the 4-hour race window starting 2 Dec 2026 17:15 WIB.

## Strategy

Two layers, both long-only:

- **Core (85%):** buys 85% of equity on the first tradable bar and holds it to the end-of-window flatten. A full-size round trip costs ~35 bps (4 bps fee + 2 bps slippage + ~14 bps of constant-product impact each way at dev depths) while a typical 1-minute move is ~7.5 bps of noise, so churning the whole position loses to fees. The core rides the drift instead.
- **Slice ($120):** one momentum slice at a time, bought from the 15% cash reserve when the 5-bar return clears a volatility-adaptive threshold (0.7× the 60-bar stdev of 5-bar returns, floored at 6 bps, capped at 19 bps). It is sold when the 5-bar return turns down past −0.7× the same threshold, after 8 bars, or at +40 bps from its entry close. At $120 a round trip costs ~8.5 bps, so slice trades are nearly free in dollars while they keep the bot trading often enough to meet the 20-trade guardrail on a 240-bar race window.
- **No trend exit:** on the dev window every exit that fired sold into a slide and re-bought higher, so the core simply holds.

This differs from every kit baseline: buy-and-hold and hold-cash never scalp; momentum rebalances every 24 bars on a 24-bar return; ema-cross trades EMA(8)/EMA(21) crosses with a 50% ROI / 20% stop; adx-momentum needs ADX > 25 and DI(25) > 25; rsi-bollinger needs RSI < 30 under the lower Bollinger band. None of them holds a core plus a volatility-adaptive momentum slice.

## Local dev grade

Graded with the kit's own command (`node cli/makefun.mjs grade-local --kit <kit> --bot . --driver process`) on the frozen 24h dev window (1,440 one-minute bars, 30 Nov 10:00 UTC → 1 Dec 10:00 UTC):

- **Net PnL: +$9.92** (dev gate needs > $0) — official kit grade, `result_sha256 aa373a05baaefd2c1c43c65cbeca6063a14e3315caf8804fa676e1b7d05c6a04`
- **Trades: 161** (≥ 20 per 240 bars in every 240-bar block of the offline replica: 25, 28, 25, 24, 33, 26)
- **Max drawdown: 3.50%** (guardrail ≤ 25%)
- **Rejected orders: 0**; the two grade executions produced byte-identical action logs (deterministic)

Split check: the first half of the dev window (choppy, −190 bps draw) loses ~$11, the second half (rally, +246 bps) gains ~$24 — the bot is long-biased by design, so its race result rides the race window's drift. Treat it as a lottery ticket: two earlier BTC races placed ~2,400th in fields this crowded, far outside the top-50 prize zone.

## Run it

```sh
python3 -P -s main.py
```

Python 3.13, standard library only. Speaks `agent-fun/bars-replay/v1` (newline-delimited JSON on stdin/stdout) through `vendor/makefun_bars.py`, a byte-for-byte copy of the kit's Python SDK shim. Deterministic: pure float arithmetic over the closes seen so far — no randomness, no wall clock, no files, no network — so two runs on the same bars produce byte-identical replies.

## Files

- `main.py` — the bot
- `vendor/makefun_bars.py` — kit SDK shim, copied verbatim
- `LICENSE` — MIT
- `.makefun/owner.json` — claim file naming the payout wallet
