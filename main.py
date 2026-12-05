# BTC Ledger bot: trend-gated rotation with a drawdown brake, in Python 3.13 with the standard library only.
#
# The strategy in one paragraph: for each of ETH, SOL and RAY (quoted in BTC) it keeps a fast and a slow
# exponential average of the close and a 16-candle momentum. It buys an asset only when the trend is up on
# both averages and momentum clears a fee hurdle (a round trip costs 0.6% in fees, so a faint signal is a
# loss, not a trade), sizes the buy in tiers by trend strength, and caps total exposure so most of the
# account stays in BTC. It sells the whole position when the trend breaks or a volatility-scaled trailing
# stop is hit, and a portfolio drawdown brake blocks new buys, then forces exits, as the equity curve falls
# from its peak: the score is final BTC times one minus the worst drawdown, so keeping the drawdown shallow
# is worth as much as the gains. STRATEGY.md says the same at length.
#
# The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way, nothing else on either stream:
#   - In: one closed 15-minute candle per line, quoted in BTC:
#       {"asset":"ETH","t":<close, ms>,"open":"...","high":"...","low":"...","close":"...","volume":"0"}
#     Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit; volume is always "0". Each
#     step sends one line per asset in the order ETH, SOL, RAY; an asset with no candle gets no line.
#   - Out: exactly one decision per input line, for that line's asset, flushed before the next line is read:
#       {"action":"hold"}  |  {"action":"buy","pct":N}  |  {"action":"sell","pct":N}   (N a whole 20..100)
#     Any other answer counts as a hold. Read lines until end of input, then exit.
#
# How it tracks the replay (it is told no balances, so it mirrors the ledger from the lines and its own
# decisions): an order decided on an asset's line fills at the open of that asset's next candle, so when the
# asset's next line closes exactly one step later the order filled, at that line's open; when the next line
# is later, the order was rejected (no candle) and nothing changed; an order on the last step never fills.
# Buys reserve their spend against the BTC balance until they fill; a sell's quantity is fixed at decision
# time from the latest close. The mirror is exact for fills and a close estimate for total holdings E (the
# fills of assets whose line has not yet arrived in the current step are applied when their line comes), so
# position sizes are computed from E with a safety margin and a buy is never sent that the mirror shows the
# balance cannot fund.
#
# Laid out like an entrant's repository: the grader runs `python3 -P -s /bot/main.py` with this directory
# mounted at /bot. The bot is deterministic: no randomness, no clock, no network; the same lines in give
# the same decisions out on every run.

import json
import math
import sys

STEP_MS = 15 * 60_000
TOTAL_STEPS = 288  # the window's steps, fixed by the rules (practice and final alike)
PBTC = 10 ** 12
FEE_NUM, FEE_DEN = 9970, 10000  # a 0.3% fee on every fill and on the closing sale

ASSETS = ("ETH", "SOL", "RAY")

# Signal windows, in candles of one asset (a candle is 15 minutes).
WARMUP = 40          # candles of history before any entry (10 hours)
EMA_FAST_SPAN = 10   # 2.5 hours
EMA_SLOW_SPAN = 40   # 10 hours
MOM_N = 16           # momentum lookback: 4 hours
VOL_N = 32           # volatility lookback for log-return stdev

# Entry gate: the trend must be up and momentum must clear the fee hurdle by a margin.
MOM_MIN = 0.012      # 1.2% over 4h: twice the 0.6% round-trip fee, so a signal must promise real edge
TIER1, TIER2, TIER3 = 25, 32, 40        # target position, % of total holdings, by strength
STR_T2, STR_T3 = 0.012, 0.020           # strength thresholds for the higher tiers
MAX_PER_ASSET = 45                      # % of total holdings in one asset
MAX_INVESTED = 85                       # % of total holdings across all assets

# Exits.
MIN_HOLD = 6             # candles before a trend exit may fire (a hard stop ignores this)
HARD_STOP = 0.09         # sell at once when the close is 9% under the fill price
TRAIL_MIN, TRAIL_MAX, TRAIL_VOL = 0.045, 0.10, 5.0  # trailing stop: clamp(5 * sigma, 4.5%, 10%)

# Portfolio drawdown brake, on the mirrored equity curve.
DD_NO_BUY = 0.07     # past this drawdown, no new buys
DD_EXIT = 0.11       # past this, every position is sold on its next line
DD_COOLDOWN = 24     # steps of cooldown after a brake exit, before buys resume

# Endgame and the eligibility fallback (an entry needs at least one filled trade).
LATE_NO_BUY = 20         # steps from the end when new buys stop
FORCE_STEP = 192         # if nothing has filled by this step, take one small careful trade
FORCE_HOLD_MAX = 24      # candles the forced trade may live before it is closed out


def after_fee(x):
    return x * FEE_NUM // FEE_DEN


def value(qty, price):
    return qty * price // PBTC


class Asset:
    """One asset's view: price history, signal state, and the mirrored position."""

    def __init__(self):
        self.closes = []          # every close seen, as ints (pBTC per whole unit)
        self.latest = 0           # latest close (the ledger's mark for this asset)
        self.ema_fast = None
        self.ema_slow = None
        self.qty = 0              # mirrored position, 10^-12 units
        self.pending = None       # (side, amount, decided_t): buy amount is spend, sell amount is qty
        self.entry_price = 0      # open the current position filled at
        self.entry_candles = 0    # candles of this asset seen since the fill
        self.peak_close = 0       # highest close since the fill
        self.forced = False       # the current position is the eligibility fallback trade

    def push_close(self, close):
        self.closes.append(close)
        self.latest = close
        kf = 2.0 / (EMA_FAST_SPAN + 1)
        ks = 2.0 / (EMA_SLOW_SPAN + 1)
        if self.ema_fast is None:
            self.ema_fast = float(close)
            self.ema_slow = float(close)
        else:
            self.ema_fast += (close - self.ema_fast) * kf
            self.ema_slow += (close - self.ema_slow) * ks
        if self.qty > 0:
            self.entry_candles += 1
            if close > self.peak_close:
                self.peak_close = close

    def momentum(self, n=MOM_N):
        if len(self.closes) <= n:
            return 0.0
        return self.closes[-1] / self.closes[-1 - n] - 1.0

    def sigma(self):
        """Per-candle volatility: stdev of the last VOL_N log returns, floored and capped."""
        closes = self.closes[-(VOL_N + 1):]
        if len(closes) < 8:
            return 0.004
        rets = [math.log(closes[i + 1] / closes[i]) for i in range(len(closes) - 1)]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return min(0.05, max(0.0008, math.sqrt(var)))

    def strength(self):
        """Trend strength: EMA spread plus half the 4h momentum, as a fraction."""
        if not self.ema_slow:
            return 0.0
        return (self.ema_fast / self.ema_slow - 1.0) + 0.5 * self.momentum()


class Book:
    """The mirrored ledger: BTC balance, per-asset state, and the equity peak for the brake."""

    def __init__(self):
        self.btc = PBTC  # 1 BTC in pBTC
        self.assets = {a: Asset() for a in ASSETS}
        self.step_t = None        # close time of the step being answered
        self.step_index = -1      # 0-based count of steps seen
        self.equity_peak = PBTC   # mirrored equity peak (per line, an estimate of the step marks)
        self.cooldown_until = -1  # step index through which buys are blocked after a brake exit
        self.trades_filled = 0

    def equity(self):
        e = self.btc
        for st in self.assets.values():
            if st.qty > 0 and st.latest:
                e += value(st.qty, st.latest)
        return e

    def available_btc(self):
        """BTC a new buy may spend: the mirrored balance less every unfilled buy's spend. A buy's spend
        leaves the balance only at its fill, but reserving it from the decision on is the safe side, and
        it is exactly the replay's own test (a buy is rejected when its spend exceeds the balance less
        the spends of the buys still waiting to fill)."""
        reserved = 0
        for st in self.assets.values():
            if st.pending is not None and st.pending[0] == "buy":
                reserved += st.pending[1]
        return self.btc - reserved

    def apply_pending(self, st, t, open_):
        """Resolve the asset's pending order on its new line: filled at this open when the line is exactly
        one step after the decision, rejected (no candle) when it is later. Clears the pending either way."""
        if st.pending is None:
            return
        side, amount, decided_t = st.pending
        st.pending = None
        if t != decided_t + STEP_MS:
            return
        if side == "buy":
            qty = after_fee(amount) * PBTC // open_
            if qty == 0:
                return
            self.btc -= amount
            st.qty += qty
            st.entry_price = open_
            st.entry_candles = 0
            st.peak_close = open_
        else:
            qty = min(amount, st.qty)
            if qty == 0:
                return
            self.btc += after_fee(value(qty, open_))
            st.qty -= qty
            if st.qty == 0:
                st.entry_price = 0
                st.forced = False
        self.trades_filled += 1


HOLD = {"action": "hold"}
BOOK = Book()


def decide_line(line):
    """The decision for one candle line, per the strategy in the header and STRATEGY.md."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t = c.get("asset"), c.get("t")
    open_s, close_s = c.get("open"), c.get("close")
    if asset not in ASSETS or type(t) is not int:
        return HOLD
    for s in (open_s, close_s):
        if not (isinstance(s, str) and s.isascii() and s.isdigit() and len(s) <= 20):
            return HOLD
    open_, close = int(open_s), int(close_s)
    book = BOOK
    st = book.assets[asset]

    if t != book.step_t:
        book.step_t = t
        book.step_index += 1
    book.apply_pending(st, t, open_)
    st.push_close(close)

    equity = book.equity()
    if equity > book.equity_peak:
        book.equity_peak = equity
    drawdown = 1.0 - equity / book.equity_peak if book.equity_peak else 0.0
    remaining = TOTAL_STEPS - 1 - book.step_index

    # --- Holding: the exits. A sell of 100% always closes the whole position. ---
    if st.qty > 0 and st.pending is None:
        trail = min(TRAIL_MAX, max(TRAIL_MIN, TRAIL_VOL * st.sigma()))
        sell = (
            close < st.entry_price * (1.0 - HARD_STOP)
            or drawdown > DD_EXIT
            or (st.entry_candles >= 4 and close < st.peak_close * (1.0 - trail))
            or (st.entry_candles >= MIN_HOLD and close < st.ema_slow and st.ema_fast < st.ema_slow)
            or (st.forced and st.entry_candles >= FORCE_HOLD_MAX)
        )
        if sell:
            st.pending = ("sell", st.qty, t)
            return {"action": "sell", "pct": 100}
        return HOLD

    if st.qty > 0 or st.pending is not None:
        return HOLD

    # --- Flat: the entries. ---
    if len(st.closes) < WARMUP or remaining < LATE_NO_BUY:
        return HOLD
    if book.step_index <= book.cooldown_until or drawdown > DD_NO_BUY:
        return HOLD

    # The eligibility fallback: late in the window with nothing filled, take one small careful trade.
    if (book.trades_filled == 0 and book.step_index >= FORCE_STEP
            and not any(s.qty > 0 or s.pending is not None for s in book.assets.values())
            and st.momentum() > -0.02 and close > st.ema_slow * 0.98):
        return _buy(book, st, 20, t, equity, forced=True)

    if not (close > st.ema_slow and st.ema_fast > st.ema_slow and st.momentum() >= MOM_MIN):
        return HOLD
    strength = st.strength()
    tier = TIER3 if strength >= STR_T3 else TIER2 if strength >= STR_T2 else TIER1
    invested = 0
    for s in book.assets.values():
        if s.qty > 0 and s.latest:
            invested += value(s.qty, s.latest)
        if s.pending is not None and s.pending[0] == "buy":
            invested += s.pending[1]
    invested_pct = invested * 100.0 / equity if equity else 100.0
    target = min(tier, MAX_PER_ASSET, MAX_INVESTED - invested_pct)
    if target < 20:
        return HOLD
    return _buy(book, st, int(target), t, equity, forced=False)


def _buy(book, st, pct, t, equity, forced):
    """Record a buy of pct% of holdings, shrunk to what the mirrored balance can fund; hold if under 20%."""
    spend = equity * pct // 100
    avail = book.available_btc()
    if spend > avail:
        pct = avail * 100 // equity if equity else 0
        if pct < 20:
            return HOLD
        spend = equity * pct // 100
    st.pending = ("buy", spend, t)
    st.forced = forced
    return {"action": "buy", "pct": pct}


def main():
    """Answer every line on stdin with one decision line on stdout, flushed at once, until end of input."""
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        try:
            answer = decide_line(line)
        except Exception:
            answer = HOLD
        out.write(json.dumps(answer, separators=(",", ":")) + "\n")
        out.flush()


main()
