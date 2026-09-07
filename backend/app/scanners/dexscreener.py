import httpx

from backend.app.services.outcome_timing import utcnow


DEXSCREENER_URL = "https://api.dexscreener.com/latest/dex/search"


async def search_tokens(query: str) -> dict:
    """
    Search DexScreener and return Solana pairs only.
    """

    async with httpx.AsyncClient(timeout=15.0) as client:
        request_started_at = utcnow()
        response = await client.get(
            DEXSCREENER_URL,
            params={"q": query},
        )
        observed_at = utcnow()

        response.raise_for_status()

        data = response.json()

        solana_pairs = [
            pair
            for pair in data.get("pairs", [])
            if pair.get("chainId") == "solana"
        ]

        for pair in solana_pairs:
            pair['_price_request_started_at'] = request_started_at
            pair['_price_observed_at'] = observed_at

        return {
            "pairs": solana_pairs
        }
