import os
import traceback
import unittest
from unittest.mock import patch

import httpx

from backend.app.analyzers import solana_safety as safety


SECRET = "fake-secret-for-redaction-test"


class HeliusErrorRedactionTests(unittest.IsolatedAsyncioTestCase):
    async def invoke(self, handler):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch.dict(os.environ, {"HELIUS_API_KEY": SECRET}), patch.object(
            safety.httpx, "AsyncClient", return_value=client
        ) as factory:
            try:
                return await safety.helius_rpc("getTokenSupply", ["fake-token"])
            finally:
                factory.assert_called_once_with(timeout=30.0)

    async def assert_safe_failure(self, handler, message):
        try:
            await self.invoke(handler)
        except safety.HeliusRPCError as error:
            rendered = "".join(traceback.format_exception(error))
            for text in (str(error), repr(error), rendered):
                self.assertNotIn(SECRET, text)
                self.assertNotIn("api-key=", text)
                self.assertNotIn("mainnet.helius-rpc.com", text)
            self.assertEqual(str(error), message)
        else:
            self.fail("Expected a safe exception, not a fallback result")

    async def test_http_failures_are_redacted_without_retries(self):
        for status in (401, 429, 500):
            with self.subTest(status=status):
                calls = []
                def handler(request):
                    calls.append(request)
                    return httpx.Response(status, text=SECRET)
                await self.assert_safe_failure(handler, f"Helius RPC HTTP {status}")
                self.assertEqual(len(calls), 1)

    async def test_transport_failures_and_tracebacks_are_redacted(self):
        for error_type in (httpx.ConnectError, httpx.ReadTimeout):
            with self.subTest(error_type=error_type):
                def handler(request):
                    raise error_type(str(request.url), request=request)
                await self.assert_safe_failure(handler, "Helius RPC transport failure")

    async def test_provider_payload_is_not_printed(self):
        await self.assert_safe_failure(
            lambda request: httpx.Response(200, json={"error": {
                "code": -32005, "message": SECRET, "data": str(request.url)}}),
            "Helius RPC provider error (code -32005)",
        )

    async def test_non_numeric_provider_code_is_not_printed(self):
        for error in ({"code": SECRET, "message": SECRET}, SECRET):
            with self.subTest(error_shape=type(error).__name__):
                await self.assert_safe_failure(
                    lambda request: httpx.Response(200, json={"error": error}),
                    "Helius RPC provider error",
                )

    async def test_invalid_json_is_redacted(self):
        await self.assert_safe_failure(
            lambda request: httpx.Response(200, text=SECRET),
            "Helius RPC returned invalid JSON",
        )

    async def test_invalid_response_shapes_fail_explicitly(self):
        for payload, message in (
            ([SECRET], "Helius RPC returned an invalid response"),
            ({"message": SECRET}, "Helius RPC response is missing result"),
        ):
            await self.assert_safe_failure(
                lambda request: httpx.Response(200, json=payload), message,
            )

    async def test_successful_result_and_request_are_unchanged(self):
        import json
        result = {"value": {"uiAmountString": "1000"}}
        def handler(request):
            self.assertEqual(request.url.params["api-key"], SECRET)
            self.assertEqual(json.loads(request.content), {
                "jsonrpc": "2.0", "id": 1,
                "method": "getTokenSupply", "params": ["fake-token"],
            })
            return httpx.Response(200, json={"result": result})
        self.assertEqual(await self.invoke(handler), result)

    async def test_missing_key_does_not_create_client(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            safety.httpx, "AsyncClient"
        ) as factory:
            with self.assertRaisesRegex(RuntimeError, "HELIUS_API_KEY is not configured"):
                await safety.helius_rpc("getTokenSupply", [])
            factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
