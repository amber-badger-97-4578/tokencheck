# TokenCheck — Before You Buy on Solana

Paste any Solana token address and get a plain-English safety report in seconds.
TokenCheck reads live CoinGecko onchain data — liquidity, pool age, mint & freeze
authority, honeypot flags, holder concentration, developer holdings and recent
sell pressure — and turns it into a 0–100 safety score with a clear verdict and
an explanation a first-time buyer can actually understand.

**Live demo:** https://being-mixer-tissue-bringing.trycloudflare.com

No wallet connection. No sign-up. No jargon.

## Why this exists

Every day, new Solana tokens launch with mint authority left on, a handful of
wallets holding most of the supply, and a few thousand dollars of liquidity.
The data to spot those traps already exists — it is just buried in explorer
pages and API responses that normal people cannot read. TokenCheck is the
30-second check you run before you buy, the same way you would read a label
before eating something.

## What it checks

| Check | Why it matters |
| --- | --- |
| Pool liquidity | Thin liquidity means your sell can crash the price — or not fill at all. |
| Pool age | Most rug pulls happen in a token's first hours or days. |
| Mint authority | If it is on, the creator can print unlimited tokens and dilute you to zero. |
| Freeze authority | If it is on, the creator can freeze your wallet so you cannot sell. |
| Honeypot flag | Buys work, sells are blocked. The oldest trap in crypto. |
| Holder concentration | If the top 10 wallets hold most of the supply, one seller can wipe out the price. |
| Developer holdings | A dev still holding a big chunk can dump on buyers at any time. |
| Sell pressure (24h) | If most recent trades are sells, people are heading for the exit. |

Each check is scored transparently: the report shows exactly which signals
passed, warned or failed, and how many points each one cost. Regulated
stablecoins (USDC, USDT, …) are handled specially — issuer mint/freeze
controls are explained as a trust assumption instead of being scored as a rug.

## Screenshots

![Home](screenshots/01-home.png)
![BONK report](screenshots/02-bonk-report.png)
![High-risk report](screenshots/03-risky-report.png)

## How CoinGecko API is used

CoinGecko onchain data is the core of the product — every number and every
check in the report comes from it. The server calls these onchain endpoints
for the Solana network:

- `GET /onchain/networks/solana/tokens/{address}` — price, market cap, FDV,
  total pool liquidity (`total_reserve_in_usd`), 24h volume, top pools.
- `GET /onchain/networks/solana/tokens/{address}/info` — token security info:
  `mint_authority`, `freeze_authority`, `is_honeypot`, holder count and
  distribution (`holders.distribution_percentage.top_10`),
  `developer_holding_percentage`, GT score and verification status.
- `GET /onchain/networks/solana/tokens/{address}/pools` — top pools with
  `reserve_in_usd`, `pool_created_at`, 24h buy/sell transaction counts and
  price-change percentages, used for pool age and sell-pressure checks.

When `COINGECKO_API_KEY` is set, requests go to
`https://api.coingecko.com/api/v3/onchain/...` with the key in the
`x-cg-demo-api-key` header, kept strictly server-side. Without a key, the app
falls back to the public GeckoTerminal API (CoinGecko's onchain DEX product)
so the demo keeps working. Responses are cached for 2 minutes to respect rate
limits, and the UI attributes the data to CoinGecko on every report.

## How Solana is used

TokenCheck is built for Solana tokens specifically:

- It validates Solana mint addresses (base58, 32–44 characters) before querying.
- All data is read from Solana DEX pools (Raydium, Orca, Meteora, Pump.fun, …)
  through CoinGecko's `solana` network onchain endpoints.
- The checks map directly to Solana token mechanics: SPL mint authority,
  freeze authority, LP pool reserves and holder distribution.
- No wallet connection, signing or transactions are required — reading public
  onchain data is enough to warn a buyer before they ever connect a wallet.

## Run it yourself

Requirements: Python 3.10+ (standard library only, nothing to install).

```bash
git clone <this-repo>
cd tokencheck
cp .env.example .env   # optional: add your CoinGecko API key
export $(cat .env | xargs)   # or set COINGECKO_API_KEY in your shell
python3 app.py
# open http://localhost:8080
```

Get a free CoinGecko API key (Demo plan, no credit card) at
https://www.coingecko.com/en/api/pricing — the app also runs without one via
the public GeckoTerminal API, at lower rate limits.

## Project structure

```
app.py               # stdlib-only server: API proxy, risk scoring, static hosting
static/index.html    # single-page UI (no build step)
screenshots/         # README screenshots
.env.example         # configuration template (no real keys)
```

## Disclaimer

TokenCheck is an educational risk summary, not financial advice. A good score
does not guarantee a token is safe, and a bad score does not prove a scam.
Always do your own research and never spend more than you can afford to lose.

Data by [CoinGecko](https://www.coingecko.com/en/api).
