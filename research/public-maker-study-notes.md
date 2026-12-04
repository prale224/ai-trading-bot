# Public maker execution lab (PAPER)
This isolated public-data study never authenticates, sends an order, uses a real holding, buys, sells or deploys to YARVIS live. Public market data is observed, and only fixed hypothetical account-independent measurements are calculated. XRP is not included.

## Free tools reviewed
- [NautilusTrader](https://nautilustrader.io/docs/latest/concepts/backtesting/trade-execution/) (open source): trade-driven matching, explicit queue position, latency and fee modeling. Its [integration list](https://nautilustrader.io/docs/latest/integrations/) did not establish Revolut X support. Adopted concepts in an isolated, standard-library Python paper study, not the package's live modules.
- [Hummingbot Pure Market Making](https://hummingbot.org/strategies/v1-strategies/pure-market-making/) and [connectors](https://hummingbot.org/exchanges/): inventory bounds, order lifetime, spread accounting. Reviewed project, not installed; no verified native Revolut X connector.
- [Revolut X public market API](https://developer.revolut.com/docs/api/revolut-x-crypto-exchange): verified public GET endpoint definitions for order books and paginated market trades. No signing or private API in this module.

## What's implemented
Validate source timestamp and region, positive ordered depth, continuous observation intervals. Consume only subsequent actual market prints crossing the modeled quote; a stress case additionally requires observed volume ahead plus virtual amount. Expire stale hypothetical quotes, bound inventory to a single small virtual allocation, mark and close remaining virtual inventory using visible bid depth and modeled taker fee. Analyze ideal maker versus extra stress. Do not equate missing quotes with successful fills. No fitting to these observations.

## Quality boundary
A successful runtime and short sample are NOT profitability or live readiness. Paper fills are proxies: unknown quote activation, queue cancellation, order lot sizes/eligibility, latency, matching priority, market impact and actual fees/venue acceptance are not established. Report count and net percentage separately from genuine financial profit. Repeated fixed forward observations can reject a paper model, not prove future profit. No live deployment, account actions, keys, leverage or real financial transactions are included.
