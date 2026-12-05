# Strategy

The bot trades ETH, SOL and RAY against BTC on 15-minute candles. It starts with 1 BTC of paper money
and its score is the BTC it finishes with, times one minus its worst drawdown — so the strategy is
built in that order: first do not give BTC back, then take the trends that are actually there. It is a
trend-follower with a fee hurdle and a drawdown brake, and it is happy to sit in BTC for the whole
window when nothing clears the bar (one small fallback trade excepted, below, so the entry always has
the filled trade the ranking requires).

## Keeping track

The replay tells the bot nothing but candle lines, so the bot mirrors the ledger itself: the BTC
balance, each asset's quantity, and each position's fill price, updated from the lines and its own
decisions. An order decided on an asset's line fills at the open of that asset's next candle, so when
the asset's next line closes exactly one step later the order filled at that line's open; when the
next line is later, the order was rejected (no candle) and nothing changed. Buys reserve their spend
against the balance from the moment they are decided. Total holdings E is the balance plus every
position at its latest close, exactly as the replay reckons it, with one deliberate conservatism: the
fills of assets whose line has not yet arrived in the current step are applied when their line comes,
so a buy is sized from a slightly understated balance and is never one the replay would reject for
lack of BTC.

## Signals

Per asset, from its closes alone:

- a fast (10-candle, 2.5 h) and a slow (40-candle, 10 h) exponential moving average;
- momentum: the close against the close 16 candles (4 h) earlier;
- volatility: the standard deviation of the last 32 log returns, used to scale the trailing stop.

No entries are taken in an asset's first 40 candles, while the averages settle.

## Entries

An asset is bought only when all three hold: the close is above the slow average, the fast average is
above the slow average, and 4-hour momentum is at least **+1.2%** — twice the 0.6% round trip the 0.3%
fee charges on the way in and out, so a signal must promise real edge after fees, not just motion.

Position size is a target share of total holdings, tiered by trend strength (the EMA spread plus half
the momentum): 25% for a qualifying trend, 32% for a stronger one, 40% for the strongest — capped at
45% in any one asset and 85% across all three, so at least 15% of the account always stays in BTC.
The buy's `pct` is that target (the bot is flat in the asset when it buys), shrunk if the mirrored
balance cannot fund it; a target under the 20% minimum trade size is not sent.

## Exits

A position is sold in full (a sell of 100% always closes it) when any of these fires:

- **Hard stop:** the close is 9% under the fill price.
- **Trailing stop:** the close falls more than clamp(5σ, 4.5%, 10%) below the highest close since the
  fill, after at least 4 candles.
- **Trend break:** after at least 6 candles, the close is under the slow average and the fast average
  has crossed under it too.
- **Drawdown brake:** the mirrored equity curve is more than 11% under its peak.

## The drawdown brake

The bot tracks its mirrored equity peak. Past a 7% drawdown it stops opening new positions; past 11%
it sells whatever it holds on each asset's next line and then stays out for 24 steps. Because the
score multiplies the final BTC by one minus the worst drawdown, a shallow drawdown is worth as much
as the same percentage of gains, and the brake is what keeps a bad window from compounding.

## Endgame and the fallback

New buys stop 20 steps before the window's end (a late fill pays the fee twice — in, and at the
closing sale — for almost no time in the market). If nothing has filled by step 192, the bot takes
one small, careful trade instead: a 20% buy of the first asset whose momentum is better than −2% and
whose close is within 2% under its slow average, closed by the usual exits or after 24 candles at the
latest. That guarantees the entry has the filled trade the ranking requires, at a bounded cost.

## Determinism and limits

The bot is a single Python file, standard library only. It keeps no state between runs, uses no
randomness, no clock and no network: the same candle lines in give the same decision lines out, which
the two grading executions require. Its arithmetic on prices and amounts is exact integer math in
pBTC; floats are used only inside the signals. It answers each line from at most 288 closes of
history per asset, far inside the 300-second wall budget (a full practice run takes well under a
second of the bot's own time).

## Practice window

On the kit's practice window (the 288 candles closing 2026-12-01T00:15Z to 2026-12-04T00:00Z) the
bot finishes with 1.0532 BTC, a worst drawdown of 1.62%, a score of 1.0361 BTC over 9 trades — against
1.0000 BTC for never trading (which ranks below every entry that traded) and 0.6209 BTC for the kit's
own momentum baseline (440 trades: the fee bleed this strategy's hurdle exists to avoid). The
parameters were chosen on that window and then kept only where they also behaved on the same window
run backwards and in halves: a stricter momentum gate and slower averages helped in both directions,
which is the behaviour wanted for a final window nobody has seen.
