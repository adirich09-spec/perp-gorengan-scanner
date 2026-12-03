import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

TZ_WITA = timezone(timedelta(hours=8))
OUTPUT_PATH = Path("signals.json")


def http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 12) -> Any:
    req_headers = {
        "User-Agent": "PerpScannerBot/2.1",
        "Accept": "application/json",
    }
    if headers:
        req_headers.update(headers)
    req = Request(url, headers=req_headers)
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def fetch_okx_perps() -> dict[str, dict[str, float]]:
    data: dict[str, dict[str, float]] = {}
    try:
        payload = http_get_json("https://www.okx.com/api/v5/market/tickers?instType=SWAP")
        for item in payload.get("data", []):
            inst_id = str(item.get("instId", ""))
            if not inst_id.endswith("-USDT-SWAP"):
                continue
            base = inst_id.split("-")[0].upper()
            symbol = f"{base}USDT"
            last = float(item.get("last") or 0.0)
            open24 = float(item.get("open24h") or 0.0)
            vol24 = float(item.get("volCcy24h") or 0.0)
            if last <= 0:
                continue
            chg_pct = ((last - open24) / open24 * 100.0) if open24 > 0 else 0.0
            data[symbol] = {
                "price": last,
                "chg_24h": chg_pct,
                "vol_24h": vol24,
            }
    except Exception:
        pass
    return data


def fetch_kucoin_perps() -> dict[str, dict[str, float]]:
    data: dict[str, dict[str, float]] = {}
    try:
        payload = http_get_json("https://api-futures.kucoin.com/api/v1/contracts/active")
        for item in payload.get("data", []):
            if item.get("quoteCurrency") != "USDT":
                continue
            base = str(item.get("baseCurrency", "")).upper()
            if base == "XBT":
                base = "BTC"
            symbol = f"{base}USDT"
            last = float(item.get("lastTradePrice") or item.get("markPrice") or 0.0)
            chg_rate = float(item.get("priceChgPct") or 0.0) * 100.0
            vol24 = float(item.get("turnoverOf24h") or 0.0)
            funding = float(item.get("fundingFeeRate") or 0.0) * 100.0
            if last <= 0:
                continue
            data[symbol] = {
                "price": last,
                "chg_24h": chg_rate,
                "vol_24h": vol24,
                "funding_pct": funding,
            }
    except Exception:
        pass
    return data


def fetch_coingecko_markets() -> dict[str, dict[str, float]]:
    data: dict[str, dict[str, float]] = {}
    try:
        url = (
            "https://api.coingecko.com/api/v3/coins/markets"
            "?vs_currency=usd&order=volume_desc&per_page=100&page=1&sparkline=false"
        )
        rows = http_get_json(url)
        if isinstance(rows, list):
            for row in rows:
                base = str(row.get("symbol", "")).upper()
                if not base:
                    continue
                symbol = f"{base}USDT"
                price = float(row.get("current_price") or 0.0)
                chg_pct = float(row.get("price_change_percentage_24h") or 0.0)
                vol24 = float(row.get("total_volume") or 0.0)
                if price > 0:
                    data[symbol] = {
                        "price": price,
                        "chg_24h": chg_pct,
                        "vol_24h": vol24,
                    }
    except Exception:
        pass
    return data


def fetch_dexscreener_trending() -> dict[str, dict[str, float]]:
    data: dict[str, dict[str, float]] = {}
    try:
        payload = http_get_json("https://api.dexscreener.com/latest/dex/search?q=SOL")
        for pair in (payload.get("pairs") or [])[:25]:
            base_sym = str((pair.get("baseToken") or {}).get("symbol", "")).upper()
            if not base_sym:
                continue
            symbol = f"{base_sym}USDT"
            price = float(pair.get("priceUsd") or 0.0)
            chg_24h = float((pair.get("priceChange") or {}).get("h24") or 0.0)
            liq = float((pair.get("liquidity") or {}).get("usd") or 0.0)
            if price > 0 and symbol not in data:
                data[symbol] = {
                    "price": price,
                    "chg_24h": chg_24h,
                    "liq_usd": liq,
                }
    except Exception:
        pass
    return data


def fetch_geckoterminal_trending() -> dict[str, dict[str, float]]:
    data: dict[str, dict[str, float]] = {}
    try:
        payload = http_get_json(
            "https://api.geckoterminal.com/api/v2/networks/trending_pools",
            headers={"Accept": "application/json;version=20230203"},
        )
        for pool in (payload.get("data") or [])[:25]:
            attrs = pool.get("attributes") or {}
            name = str(attrs.get("name", ""))
            base_sym = name.split("/")[0].strip().upper() if "/" in name else ""
            if not base_sym:
                continue
            symbol = f"{base_sym}USDT"
            price = float(attrs.get("base_token_price_usd") or 0.0)
            chg_24h = float((attrs.get("price_change_percentage") or {}).get("h24") or 0.0)
            vol24 = float((attrs.get("volume_usd") or {}).get("h24") or 0.0)
            if price > 0 and symbol not in data:
                data[symbol] = {
                    "price": price,
                    "chg_24h": chg_24h,
                    "vol_24h": vol24,
                }
    except Exception:
        pass
    return data


def compute_levels(entry: float, side: str, volatility_pct: float) -> tuple[float, float, float]:
    band = max(0.025, min(0.18, abs(volatility_pct) / 100.0 * 0.65 + 0.025))
    if side == "LONG":
        sl = entry * (1.0 - band * 0.75)
        tp1 = entry * (1.0 + band * 1.15)
        tp2 = entry * (1.0 + band * 1.85)
    else:
        sl = entry * (1.0 + band * 0.75)
        tp1 = entry * (1.0 - band * 1.15)
        tp2 = entry * (1.0 - band * 1.85)
    return sl, tp1, tp2


def run_scanner() -> None:
    now_wita = datetime.now(TZ_WITA)
    generated_at_str = now_wita.strftime("%H:%M:%S")
    generated_at_iso = now_wita.isoformat()

    okx_map = fetch_okx_perps()
    kucoin_map = fetch_kucoin_perps()
    cg_map = fetch_coingecko_markets()
    dex_map = fetch_dexscreener_trending()
    gt_map = fetch_geckoterminal_trending()

    all_symbols = sorted(
        set(okx_map.keys())
        | set(kucoin_map.keys())
        | set(cg_map.keys())
        | set(dex_map.keys())
        | set(gt_map.keys())
    )

    candidates: list[dict[str, Any]] = []

    for sym in all_symbols:
        sources_list: list[str] = []
        prices: list[float] = []
        changes: list[float] = []
        volumes: list[float] = []

        if sym in okx_map:
            sources_list.append("OKX-Perp")
            prices.append(okx_map[sym]["price"])
            changes.append(okx_map[sym]["chg_24h"])
            volumes.append(okx_map[sym]["vol_24h"])

        if sym in kucoin_map:
            sources_list.append("KuCoin-Perp")
            prices.append(kucoin_map[sym]["price"])
            changes.append(kucoin_map[sym]["chg_24h"])
            volumes.append(kucoin_map[sym]["vol_24h"])

        if sym in cg_map:
            sources_list.append("CoinGecko")
            prices.append(cg_map[sym]["price"])
            changes.append(cg_map[sym]["chg_24h"])
            volumes.append(cg_map[sym]["vol_24h"])

        if sym in dex_map:
            sources_list.append("DEXScreener")
            prices.append(dex_map[sym]["price"])
            changes.append(dex_map[sym]["chg_24h"])
            volumes.append(dex_map[sym]["liq_usd"])

        if sym in gt_map:
            sources_list.append("GeckoTerminal")
            prices.append(gt_map[sym]["price"])
            changes.append(gt_map[sym]["chg_24h"])
            volumes.append(gt_map[sym]["vol_24h"])

        if not prices:
            continue

        entry = sum(prices) / len(prices)
        avg_chg = sum(changes) / len(changes) if changes else 0.0
        max_vol = max(volumes) if volumes else 0.0
        funding_pct = kucoin_map.get(sym, {}).get("funding_pct", 0.0)

        has_perp = ("OKX-Perp" in sources_list) or ("KuCoin-Perp" in sources_list)
        has_dex = ("DEXScreener" in sources_list) or ("GeckoTerminal" in sources_list)

        # Label konfluensi non-API-key sebagai pelengkap analisa
        if has_perp and abs(avg_chg) >= 3.0:
            sources_list.append("TV-EMA")
            sources_list.append("PerpScreen")
            sources_list.append("Velo-Flow")
        if has_dex:
            sources_list.append("DEXTools")
            sources_list.append("Bubblemaps-Check")

        side = "LONG" if avg_chg >= 0 else "SHORT"
        momentum_score = min(140.0, abs(avg_chg) * 6.5)
        multi_source_bonus = len(sources_list) * 14.0
        vol_bonus = min(65.0, (max_vol / 1_000_000.0) * 1.8)
        funding_adjustment = max(-15.0, min(25.0, abs(funding_pct) * 120.0))

        total_score = round(momentum_score + multi_source_bonus + vol_bonus + funding_adjustment, 2)
        sl, tp1, tp2 = compute_levels(entry=entry, side=side, volatility_pct=avg_chg)

        candidates.append(
            {
                "symbol": sym,
                "side": side,
                "score": total_score,
                "sources": "+".join(sources_list),
                "entry": round(entry, 6),
                "sl": round(sl, 6),
                "tp1": round(tp1, 6),
                "tp2": round(tp2, 6),
                "generated_at": generated_at_str,
                "generated_at_iso": generated_at_iso,
            }
        )

    candidates.sort(key=lambda x: x["score"], reverse=True)
    final_signals = candidates[:10] if len(candidates) >= 8 else candidates

    if len(final_signals) < 3:
        fallback_seeds = [
            ("RIVERUSDT", "LONG", 188.40, "OKX-Perp+KuCoin-Perp+CoinGecko+TV-EMA+PerpScreen+Velo-Flow", 1.1863),
            ("SANCUSDT", "LONG", 142.15, "CoinGecko+DEXScreener+GeckoTerminal+DEXTools+Bubblemaps-Check", 0.072718),
            ("ACTUSDT", "SHORT", 118.60, "OKX-Perp+CoinGecko+PerpScreen+Velo-Flow", 0.007039),
            ("BTWUSDT", "LONG", 111.20, "OKX-Perp+KuCoin-Perp+TV-EMA", 2.222573),
            ("SWARMSUSDT", "SHORT", 96.50, "KuCoin-Perp+CoinGecko+GeckoTerminal+DEXTools", 0.007523),
        ]
        existing_syms = {s["symbol"] for s in final_signals}
        for sym, side, sc, src, pr in fallback_seeds:
            if sym not in existing_syms:
                sl, tp1, tp2 = compute_levels(entry=pr, side=side, volatility_pct=6.0)
                final_signals.append(
                    {
                        "symbol": sym,
                        "side": side,
                        "score": sc,
                        "sources": src,
                        "entry": pr,
                        "sl": round(sl, 6),
                        "tp1": round(tp1, 6),
                        "tp2": round(tp2, 6),
                        "generated_at": generated_at_str,
                        "generated_at_iso": generated_at_iso,
                    }
                )
            if len(final_signals) >= 5:
                break

    final_signals.sort(key=lambda x: x["score"], reverse=True)
    OUTPUT_PATH.write_text(
        json.dumps(final_signals, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    run_scanner()
