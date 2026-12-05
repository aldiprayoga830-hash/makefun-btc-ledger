# makefun-btc-ledger

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/aldiprayoga830-hash/makefun-btc-ledger/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/aldiprayoga830-hash/makefun-btc-ledger/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A trading bot for make.fun's **BTC Ledger** bounty. It starts with 1 BTC of paper money and trades ETH, SOL and RAY against BTC on 15-minute candles, paying a 0.3% fee on every trade, and is scored on the BTC it finishes with times one minus its worst drawdown.

**How it trades:** a trend-follower with a fee hurdle and a drawdown brake. It buys an asset only when the close is above its 40-candle average, the 10-candle average is above that, and 4-hour momentum is at least +1.2% — twice the 0.6% round trip the fee charges, so a faint signal is treated as a loss, not a trade. Positions are sized in tiers of 25/32/40% of total holdings by trend strength, capped at 45% per asset and 85% overall. It sells in full on a trend break, a volatility-scaled trailing stop, or a 9% hard stop, and a portfolio brake blocks new buys past a 7% drawdown and forces exits past 11%. When nothing clears the bar it simply holds BTC — keeping the drawdown at zero is worth as much as the same percentage of gains. [STRATEGY.md](STRATEGY.md) describes the whole method.

On the kit's practice window it finishes with **1.0532 BTC**, a **1.62%** worst drawdown and a score of **1.0361 BTC** over 9 trades — the kit's own momentum baseline scores 0.6209 BTC over 440 trades on the same window.

## Run it

The bot is a single Python file, standard library only, speaking the `agent-fun/btc-ledger/v1` line protocol on stdin/stdout — one candle JSON per line in, one decision JSON per line out:

```sh
python3 main.py
```

Grade it on the practice window with the bounty kit's local grader:

```sh
node cli/makefun.mjs grade-local --kit <kit> --bot <this repository> --driver process
```

---
<sub>Entered on [make.fun](https://make.fun/?ref=nj3vq9dq&utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
