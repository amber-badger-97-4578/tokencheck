#!/usr/bin/env python3
"""TokenCheck - Before You Buy on Solana.

A single-page consumer app that turns CoinGecko onchain data into a
plain-English safety report for any Solana token.

Data source: CoinGecko Onchain API (https://www.coingecko.com/en/api).
If COINGECKO_API_KEY is set, requests go to the CoinGecko API with the
key kept server-side. Without a key, the app falls back to the public
GeckoTerminal API (CoinGecko's onchain DEX product) so the demo still
works. Responses are cached briefly to respect rate limits.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).parent
API_KEY = os.environ.get("COINGECKO_API_KEY", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
CACHE = {}
CACHE_TTL = 120
ADDRESS_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def fetch(path):
    """GET an onchain endpoint. Returns parsed JSON or raises."""
    if API_KEY:
        url = "https://api.coingecko.com/api/v3/onchain" + path
        headers = {"Accept": "application/json", "x-cg-demo-api-key": API_KEY}
    else:
        url = "https://api.geckoterminal.com/api/v2" + path
        headers = {"Accept": "application/json"}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fnum(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def money(value):
    if value is None:
        return "unknown"
    if value >= 1_000_000_000:
        return f"${value/1e9:,.2f}B"
    if value >= 1_000_000:
        return f"${value/1e6:,.2f}M"
    if value >= 1_000:
        return f"${value/1e3:,.1f}K"
    return f"${value:,.2f}"


def check(status, title, detail, points):
    return {"status": status, "title": title, "detail": detail, "points": points}


def build_report(address):
    token = fetch(f"/networks/solana/tokens/{address}")["data"]["attributes"]
    time.sleep(0.4)
    try:
        info = fetch(f"/networks/solana/tokens/{address}/info")["data"]["attributes"]
    except Exception:
        info = {}
    time.sleep(0.4)
    try:
        pools = fetch(f"/networks/solana/tokens/{address}/pools?page=1")["data"]
    except Exception:
        pools = []
    pools = [p["attributes"] for p in pools]

    score = 100
    checks = []

    # --- Liquidity -----------------------------------------------------
    reserve = fnum(token.get("total_reserve_in_usd"))
    if reserve is None and pools:
        reserve = sum(fnum(p.get("reserve_in_usd"), 0) for p in pools)
    if reserve is None:
        checks.append(check("warn", "Liquidity unknown",
                            "CoinGecko does not report pool liquidity for this token yet.", -10))
        score -= 10
    elif reserve < 10_000:
        checks.append(check("fail", "Very thin liquidity",
                            f"Only {money(reserve)} sits in trading pools. Even a small sell "
                            "can crash the price, and exiting may be hard.", -30))
        score -= 30
    elif reserve < 50_000:
        checks.append(check("fail", "Thin liquidity",
                            f"{money(reserve)} in trading pools is low. Prices can swing "
                            "violently and large sells may not fill.", -20))
        score -= 20
    elif reserve < 250_000:
        checks.append(check("warn", "Modest liquidity",
                            f"{money(reserve)} in trading pools. Fine for small trades, "
                            "but watch slippage on bigger orders.", -10))
        score -= 10
    else:
        checks.append(check("pass", "Healthy liquidity",
                            f"{money(reserve)} sits in trading pools, so normal-sized "
                            "trades should fill without huge price impact.", 0))

    # --- Pool age ------------------------------------------------------
    created = [p.get("pool_created_at") for p in pools if p.get("pool_created_at")]
    age_days = None
    if created:
        oldest = min(created)
        try:
            dt = datetime.fromisoformat(oldest.replace("Z", "+00:00"))
            age_days = (datetime.now(timezone.utc) - dt).days
        except ValueError:
            pass
    if age_days is None:
        checks.append(check("warn", "Pool age unknown",
                            "No pool creation date is reported for this token.", -5))
        score -= 5
    elif age_days < 1:
        checks.append(check("fail", "Brand-new pool",
                            "The oldest trading pool is less than a day old. Most rug "
                            "pulls happen in a token's first hours.", -20))
        score -= 20
    elif age_days < 7:
        checks.append(check("warn", "Very young pool",
                            f"The oldest pool is {age_days} day(s) old. New tokens are "
                            "where most scams live - size positions accordingly.", -12))
        score -= 12
    elif age_days < 30:
        checks.append(check("warn", "Young pool",
                            f"The oldest pool is {age_days} days old. Still early; "
                            "the token has not survived a full market cycle.", -6))
        score -= 6
    else:
        checks.append(check("pass", "Established pool",
                            f"The oldest pool has traded for {age_days} days, which "
                            "lowers (but does not remove) rug-pull risk.", 0))

    # --- Mint / freeze authority ---------------------------------------
    # Regulated stablecoins keep issuer mint/freeze controls by design;
    # that is a trust assumption, not a rug signal.
    symbol = str(token.get("symbol") or info.get("symbol") or "").upper()
    is_stable = symbol in {"USDC", "USDT", "PYUSD", "USDS"} and bool(info.get("gt_verified"))
    mint = str(info.get("mint_authority", "unknown")).lower()
    if mint == "yes" and is_stable:
        checks.append(check("warn", "Issuer can mint (stablecoin)",
                            "As a regulated stablecoin, the issuer mints and burns "
                            "against dollar reserves. You are trusting the issuer.", -3))
        score -= 3
    elif mint == "yes":
        checks.append(check("fail", "Mint authority is ON",
                            "The creator can mint unlimited new tokens and dilute you "
                            "to zero. This is a classic rug setup.", -25))
        score -= 25
    elif mint == "no":
        checks.append(check("pass", "Mint authority is OFF",
                            "No one can create more of this token. Supply is fixed.", 0))
    else:
        checks.append(check("warn", "Mint authority unknown",
                            "CoinGecko could not confirm whether more tokens can be minted.", -5))
        score -= 5

    freeze = str(info.get("freeze_authority", "unknown")).lower()
    if freeze == "yes" and is_stable:
        checks.append(check("warn", "Issuer can freeze (stablecoin)",
                            "The issuer can freeze addresses for compliance. Normal "
                            "for regulated stablecoins, but it is a trust assumption.", -3))
        score -= 3
    elif freeze == "yes":
        checks.append(check("fail", "Freeze authority is ON",
                            "The creator can freeze your wallet's tokens so you cannot sell.", -20))
        score -= 20
    elif freeze == "no":
        checks.append(check("pass", "Freeze authority is OFF",
                            "Nobody can freeze your tokens or block your sells.", 0))
    else:
        checks.append(check("warn", "Freeze authority unknown",
                            "CoinGecko could not confirm whether wallets can be frozen.", -5))
        score -= 5

    # --- Honeypot --------------------------------------------------------
    honeypot = str(info.get("is_honeypot", "unknown")).lower()
    if honeypot == "yes":
        checks.append(check("fail", "Flagged as honeypot",
                            "This token is flagged as a honeypot: buys work, sells "
                            "are blocked or heavily taxed. Do not buy.", -40))
        score -= 40
    elif honeypot == "no":
        checks.append(check("pass", "Not a honeypot",
                            "No honeypot behaviour detected - sells appear to work.", 0))
    else:
        checks.append(check("warn", "Honeypot status unknown",
                            "Not enough data to confirm sells work normally. "
                            "Test with a tiny amount first.", -5))
        score -= 5

    # --- Holder concentration -------------------------------------------
    holders = info.get("holders") or {}
    dist = holders.get("distribution_percentage") or {}
    top10 = fnum(dist.get("top_10"))
    holder_count = holders.get("count")
    if top10 is None:
        checks.append(check("warn", "Holder data unavailable",
                            "CoinGecko does not report holder concentration for this token.", -5))
        score -= 5
    elif top10 > 70:
        checks.append(check("fail", "Whales control the supply",
                            f"The top 10 wallets hold {top10:.1f}% of supply. A single "
                            "wallet selling can wipe out the price.", -25))
        score -= 25
    elif top10 > 50:
        checks.append(check("warn", "Concentrated holders",
                            f"The top 10 wallets hold {top10:.1f}% of supply. "
                            "A few big sellers could move the price a lot.", -15))
        score -= 15
    elif top10 > 35:
        checks.append(check("warn", "Some whale concentration",
                            f"The top 10 wallets hold {top10:.1f}% of supply - "
                            "normal for memecoins, but not risk-free.", -8))
        score -= 8
    else:
        checks.append(check("pass", "Well spread holders",
                            f"The top 10 wallets hold only {top10:.1f}% of supply"
                            + (f" across {holder_count:,} holders." if holder_count else "."), 0))

    # --- Developer holdings ----------------------------------------------
    dev = fnum(info.get("developer_holding_percentage"))
    if dev is not None and dev > 10:
        checks.append(check("warn", "Developer holds a lot",
                            f"The developer wallet still holds {dev:.1f}% of supply. "
                            "If they dump, the price follows.", -15))
        score -= 15
    elif dev is not None and dev > 5:
        checks.append(check("warn", "Developer holds a chunk",
                            f"The developer wallet holds {dev:.1f}% of supply.", -8))
        score -= 8
    elif dev is not None:
        checks.append(check("pass", "Developer holdings are small",
                            f"The developer wallet holds {dev:.1f}% of supply.", 0))

    # --- Recent sell pressure (top pool, 24h) ----------------------------
    top_pool = pools[0] if pools else {}
    tx = (top_pool.get("transactions") or {}).get("h24") or {}
    buys, sells = tx.get("buys"), tx.get("sells")
    sell_ratio = None
    if is_stable:
        checks.append(check("pass", "Trading flow (stablecoin)",
                            "Buy/sell balance is not a useful risk signal for a "
                            "dollar-pegged stablecoin, so it is not scored.", 0))
    elif buys is not None and sells is not None and (buys + sells) > 0:
        sell_ratio = sells / (buys + sells)
        if sell_ratio > 0.65:
            checks.append(check("warn", "Heavy sell pressure",
                                f"In the last 24h, {sell_ratio*100:.0f}% of trades in the "
                                "top pool were sells. People are heading for the exit.", -10))
            score -= 10
        elif sell_ratio > 0.55:
            checks.append(check("warn", "More sells than buys",
                                f"Sells made up {sell_ratio*100:.0f}% of trades in the "
                                "top pool over 24h.", -5))
            score -= 5
        else:
            checks.append(check("pass", "Balanced trading",
                                f"Buys and sells look balanced over 24h "
                                f"({buys:,} buys vs {sells:,} sells in the top pool).", 0))

    score = max(0, min(100, score))
    if score >= 80:
        verdict, verdict_text = "Looks relatively safe", \
            "No major red flags in CoinGecko's onchain data. Still, no token is risk-free - only spend what you can afford to lose."
    elif score >= 60:
        verdict, verdict_text = "Proceed with caution", \
            "Some risk signals showed up. Read the warnings below and keep any position small."
    elif score >= 40:
        verdict, verdict_text = "High risk", \
            "Several red flags. Most people should skip this token or use only money they are ready to lose entirely."
    else:
        verdict, verdict_text = "Avoid", \
            "Serious red flags in the onchain data. This has the shape of a scam or a rug pull."

    price_change = top_pool.get("price_change_percentage") or {}
    return {
        "address": address,
        "name": token.get("name") or info.get("name") or "Unknown token",
        "symbol": token.get("symbol") or info.get("symbol") or "?",
        "image_url": token.get("image_url") or info.get("image_url"),
        "price_usd": fnum(token.get("price_usd")),
        "market_cap_usd": fnum(token.get("market_cap_usd")),
        "fdv_usd": fnum(token.get("fdv_usd")),
        "liquidity_usd": reserve,
        "volume_24h_usd": fnum((token.get("volume_usd") or {}).get("h24")),
        "price_change_24h": fnum(price_change.get("h24")),
        "holder_count": holder_count,
        "top10_percentage": top10,
        "pool_age_days": age_days,
        "gt_score": fnum(info.get("gt_score")),
        "verified": bool(info.get("gt_verified")),
        "score": score,
        "verdict": verdict,
        "verdict_text": verdict_text,
        "checks": checks,
        "top_pools": [
            {
                "name": p.get("name"),
                "address": p.get("address"),
                "reserve_usd": fnum(p.get("reserve_in_usd")),
                "volume_24h_usd": fnum((p.get("volume_usd") or {}).get("h24")),
                "created_at": p.get("pool_created_at"),
            }
            for p in pools[:3]
        ],
        "source": "CoinGecko Onchain API" if API_KEY else "GeckoTerminal by CoinGecko (public API)",
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/check":
            address = (parse_qs(parsed.query).get("address") or [""])[0].strip()
            if not ADDRESS_RE.match(address):
                return self.send_json(
                    {"error": "That does not look like a Solana token address. "
                              "Paste the token's mint address (32-44 characters)."}, 400)
            now = time.time()
            cached = CACHE.get(address)
            if cached and now - cached[0] < CACHE_TTL:
                return self.send_json(cached[1])
            try:
                report = build_report(address)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return self.send_json(
                        {"error": "CoinGecko has no onchain data for this address on Solana. "
                                  "Double-check the mint address."}, 404)
                if exc.code == 429:
                    return self.send_json(
                        {"error": "Data provider rate limit hit. Wait a minute and try again."}, 429)
                return self.send_json({"error": f"Data provider error ({exc.code})."}, 502)
            except Exception:
                return self.send_json({"error": "Could not reach the data provider. Try again."}, 502)
            CACHE[address] = (now, report)
            return self.send_json(report)
        if parsed.path in ("/", "/index.html"):
            body = (ROOT / "static" / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_json({"error": "Not found"}, 404)


if __name__ == "__main__":
    print(f"TokenCheck listening on :{PORT} "
          f"({'CoinGecko API key mode' if API_KEY else 'public GeckoTerminal mode'})")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
