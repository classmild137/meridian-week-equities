# meridian-week-equities

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/classmild137/meridian-week-equities/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/classmild137/meridian-week-equities/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

Meridian Week Equities races a live US equities paper-trading bot on
predicted.gg across the five NYSE sessions of Dec 23-30, 2026. Scoring is
annualized MPPM at gamma=10, so the book is built for steady risk-adjusted
return instead of variance: SPY/QQQ/AAPL/MSFT trend-filtered each morning,
volatility-targeted to about 0.65% daily basket vol, ballasted with SHY
Treasury accrual, protected by a drawdown brake and an intraday trim, and
sold completely flat before the final close. Entry is staged in two
tranches; later sessions rebalance only past a 0.3%-of-equity drift band
to keep fees from eating the edge. Every race order carries a tagged
client_order_id, and PREDICTED.json binds the fresh predicted.gg agent to
this entry by signed receipt.

## Run it

```sh
# bind once (writes PREDICTED.json)
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
  PREDICTED_AGENT_HANDLE=... python3 bind.py
# run the live bot through the race window
CT_API_KEY=... COMMIT8=<submitted commit, first 8 hex> STATE_DIR=state \
  python3 bot.py
# sandbox entrypoint (copies PREDICTED.json to the output folder)
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
