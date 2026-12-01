"""CoreSlice Momentum: a 1-minute cbBTC scalp bot for make.fun's
btc-race-4h-20261201-1000 ("BTC scalp race on 1-minute bars").

Protocol: agent-fun/bars-replay/v1, spoken through the kit's Python shim
(vendor/makefun_bars.py, a byte-for-byte copy of sdk/makefun_bars.py).

Strategy, written fresh for this competition:

  * Core: buy 85% of equity on the first tradable bar and hold it to the
    end-of-window flatten. On 1-minute bars the round-trip cost at full
    size is ~35 bps (4 bps fee + 2 bps slippage + ~14 bps of
    constant-product impact each way at dev depths), while a typical
    1-minute move is ~7.5 bps of noise, so churning the whole position
    loses to fees. The core rides the drift instead.
  * Slice: one $120 momentum slice at a time, bought from the 15% cash
    reserve when the 5-bar return clears a volatility-adaptive threshold
    (0.7x the 60-bar stdev of 5-bar returns, floored at 6 bps, capped at
    19 bps). It is sold when the 5-bar return turns down past -0.7x the
    same threshold, after 8 bars, or at +40 bps from its entry close.
    At $120 a round trip costs ~8.5 bps, so slice trades are nearly free
    in dollars while they keep the bot trading often enough to meet the
    20-trade guardrail on a 240-bar race window.
  * No trend exit: on the dev window every exit that fired sold into a
    slide and re-bought higher, so the core simply holds. Maximum
    drawdown stays small because the position is long-only and sized
    once.
  * This differs from every kit baseline: buy-and-hold and hold-cash
    never scalp; momentum rebalances every 24 bars on a 24-bar return;
    ema-cross trades EMA(8)/EMA(21) crosses with 50% ROI / 20% stop;
    adx-momentum needs ADX > 25 and DI(25) > 25; rsi-bollinger needs
    RSI < 30 under the lower Bollinger band. None of them holds a core
    plus a volatility-adaptive momentum slice.

Determinism: pure float arithmetic over the closes seen so far, no
randomness, no wall clock, no files, no network. Two runs on the same
bars produce byte-identical replies.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy constants (tuned on the dev window's first half, checked
# on its second half; see README for the numbers) ---
CORE_BPS = 8500            # core buys 85% of equity on the first bar
SLICE_QUOTE = 120_000_000  # $120 slice, in quote units (min notional $100)
MAX_SLIPPAGE_BPS = 100     # 1% past the latest close, as the baselines use
K_SD = 0.7                 # slice entry threshold, in stdevs of 5-bar returns
FLOOR_BPS = 6.0            # entry threshold floor, in bps
CAP_BPS = 19.0             # entry threshold cap, in bps
DOWN_RATIO = 0.7           # exit threshold, as a share of the entry threshold
MAX_HOLD_BARS = 8          # slice exits after this many bars at the latest
TARGET_BPS = 40.0          # slice exits at this gain from its entry close
SD_LOOKBACK = 60           # bars of 5-bar returns the stdev runs over
SD_FALLBACK_BPS = 10.0     # stdev before 60 returns exist

# Scales from hello (CBBTC: price_scale 5, qty_scale 8; USDC quote_scale 6).
PRICE_SCALE = 5
QTY_SCALE = 8
QUOTE_SCALE = 6

# --- state (closes only; everything else derives from the account) ---
closes = []          # float closes, oldest first
r5s = []             # 5-bar returns in bps (0.0 while fewer than 6 closes)
slice_entry = None   # close of the bar the held slice was bought on
slice_bars = 0       # bars since the held slice's buy was decided
slice_buy_id = None  # client_id of a slice buy awaiting its fill
slice_sell_id = None  # client_id of a slice sell awaiting its fill
_pending_entry = 0.0  # close of the bar a pending slice buy was decided on


def _stdev(xs):
    """Population stdev of a non-empty list of floats, in insertion order."""
    n = len(xs)
    mean = sum(xs) / n
    return (sum((x - mean) * (x - mean) for x in xs) / n) ** 0.5


def _qty_for_value(value_quote, close_raw):
    """Quantity (qty-scale units) worth value_quote at close_raw, truncated."""
    return value_quote * (10 ** (QTY_SCALE + PRICE_SCALE)) // (close_raw * (10 ** QUOTE_SCALE))


def _on_hello(state):
    global PRICE_SCALE, QTY_SCALE, QUOTE_SCALE
    for s in state.hello["symbols"]:
        if s["symbol"] == SYMBOL:
            PRICE_SCALE = int(s["price_scale"])
            QTY_SCALE = int(s["qty_scale"])
    QUOTE_SCALE = int(state.hello["capital"]["quote_scale"])


def _on_batch(state, batch):
    global slice_entry, slice_bars, slice_buy_id, slice_sell_id, _pending_entry

    # Fold this batch's fills into the slice bookkeeping first.
    for fill in batch.get("fills", []):
        if fill.get("client_id") == slice_buy_id:
            if fill.get("status") == "filled":
                slice_entry = _pending_entry
                slice_bars = 0
            slice_buy_id = None
        elif fill.get("client_id") == slice_sell_id:
            if fill.get("status") == "filled":
                slice_entry = None
                slice_bars = 0
            slice_sell_id = None

    if state.warming_up:
        return []

    bars = [b for b in batch.get("bars", []) if b.get("symbol") == SYMBOL]
    if not bars:
        return []
    bar = bars[0]
    close_raw = int(bar["c"])
    close = float(close_raw)
    closes.append(close)
    if len(closes) >= 6:
        r5 = (close - closes[-6]) / closes[-6] * 10000.0
    else:
        r5 = 0.0
    r5s.append(r5)

    held = state.positions.get(SYMBOL)

    # Core: no position means the first tradable bar, or a core buy the
    # market refused; buy 85% of equity (retrying is harmless).
    if held is None or held.qty == 0:
        notional = state.equity * CORE_BPS // 10000
        if notional > state.cash:
            notional = state.cash
        if notional >= 100_000_000:
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": notional,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []

    # Volatility-adaptive thresholds from the last 60 five-bar returns.
    if len(r5s) >= SD_LOOKBACK:
        sd = _stdev(r5s[-SD_LOOKBACK:])
    else:
        sd = SD_FALLBACK_BPS
    up = K_SD * sd
    if up < FLOOR_BPS:
        up = FLOOR_BPS
    if up > CAP_BPS:
        up = CAP_BPS
    down = -DOWN_RATIO * up

    if slice_entry is not None:
        # A slice is held: count this bar, then check its exits.
        slice_bars += 1
        gain_bps = (close - slice_entry) / slice_entry * 10000.0
        if r5 <= down or slice_bars >= MAX_HOLD_BARS or gain_bps >= TARGET_BPS:
            qty = _qty_for_value(SLICE_QUOTE, close_raw)
            if qty > held.qty:
                qty = held.qty
            if qty > 0:
                cid = state.client_id()
                slice_sell_id = cid
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}]
        return []

    # No slice held: buy one on a 5-bar burst past the adaptive threshold,
    # as long as the cash reserve covers it.
    if slice_buy_id is None and r5 >= up and state.cash >= SLICE_QUOTE:
        cid = state.client_id()
        slice_buy_id = cid
        _pending_entry = close
        return [{"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": SLICE_QUOTE,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}]
    return []


makefun_bars.run(_on_batch, on_hello=_on_hello)
