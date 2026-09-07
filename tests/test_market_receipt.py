import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
import httpx
from backend.app.scanners.discovery import fetch_token_pairs
from backend.app.scanners.dexscreener import search_tokens


class ReceiptTests(unittest.IsolatedAsyncioTestCase):
    async def test_primary_and_fallback_stamp_the_response_that_supplied_price(self):
        start = datetime(2026, 1, 1)
        for fallback in (False, True):
            calls = []
            def handler(req):
                calls.append(str(req.url))
                pairs = [] if fallback and len(calls) == 1 else [dict(chainId='solana',
                    pairAddress='pair', baseToken={'address': 'token'}, priceUsd='1')]
                return httpx.Response(200, json=pairs)
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with patch('backend.app.scanners.discovery.httpx.AsyncClient', return_value=client), patch(
                    'backend.app.scanners.discovery.utcnow', side_effect=[start+timedelta(seconds=i) for i in range(4)]):
                pairs = await fetch_token_pairs('token')
            offset = 2 if fallback else 0
            self.assertEqual(pairs[0]['_price_request_started_at'], start+timedelta(seconds=offset))
            self.assertEqual(pairs[0]['_price_observed_at'], start+timedelta(seconds=offset+1))

    async def test_search_stamps_receipt(self):
        start = datetime(2026, 1, 1)
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200,
                                  json={'pairs': [{'chainId': 'solana', 'pairAddress': 'pair'}]})))
        with patch('backend.app.scanners.dexscreener.httpx.AsyncClient', return_value=client), patch(
                'backend.app.scanners.dexscreener.utcnow', side_effect=[start, start+timedelta(seconds=2)]):
            result = await search_tokens('token')
        self.assertEqual(result['pairs'][0]['_price_observed_at'], start+timedelta(seconds=2))
