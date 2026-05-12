"""
tests/test_handlers_local.py

Local unit tests using moto (mock AWS) — no real AWS calls.
Run: pip install moto[all] pytest && pytest tests/
"""

import json
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

# Stub out opensearch-py and requests-aws4auth so tests run without them installed
for mod_name in ["opensearchpy", "requests_aws4auth"]:
    stub = types.ModuleType(mod_name)
    stub.OpenSearch = MagicMock
    stub.RequestsHttpConnection = MagicMock
    stub.AWS4Auth = MagicMock
    sys.modules[mod_name] = stub

# Point lambdas at our source
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambdas"))


class TestIndexerHandler(unittest.TestCase):
    def _make_event(self, body: dict) -> dict:
        return {"body": json.dumps(body)}

    @patch("indexer.handler.get_os_client")
    @patch("indexer.handler.embed")
    def test_index_text(self, mock_embed, mock_os):
        mock_embed.return_value = [0.1] * 1536
        mock_client = MagicMock()
        mock_client.indices.exists.return_value = True
        mock_client.bulk.return_value = {"items": []}
        mock_os.return_value = mock_client

        from indexer import handler

        event = self._make_event({"text": "Hello world test document.", "doc_type": "test"})
        resp  = handler.lambda_handler(event, {})
        self.assertEqual(resp["statusCode"], 200)
        body = json.loads(resp["body"])
        self.assertGreater(body["indexed"], 0)

    def test_missing_body_returns_400(self):
        from indexer import handler
        resp = handler.lambda_handler({"body": "{}"}, {})
        self.assertEqual(resp["statusCode"], 400)


class TestQuerierHandler(unittest.TestCase):
    def _make_event(self, body: dict) -> dict:
        return {"body": json.dumps(body)}

    @patch("querier.handler.get_os_client")
    @patch("querier.handler.call_claude")
    @patch("querier.handler.embed")
    def test_rag_query(self, mock_embed, mock_claude, mock_os):
        mock_embed.return_value = [0.1] * 1536
        mock_claude.return_value = "Claude's answer here."

        mock_client = MagicMock()
        mock_client.search.return_value = {
            "hits": {
                "hits": [
                    {"fields": {"text": ["Relevant doc text"], "doc_type": ["test"]}, "_score": 0.9}
                ]
            }
        }
        mock_os.return_value = mock_client

        from querier import handler

        event = self._make_event({"query": "Tell me about Lambda", "mode": "rag"})
        resp  = handler.lambda_handler(event, {})
        self.assertEqual(resp["statusCode"], 200)
        body = json.loads(resp["body"])
        self.assertIn("answer", body)
        self.assertIn("sources", body)

    def test_sentiment_mode(self):
        from querier import handler
        with patch("querier.handler.call_claude", return_value="Positive sentiment."):
            event = self._make_event({"query": "I love this!", "mode": "sentiment"})
            resp  = handler.lambda_handler(event, {})
            self.assertEqual(resp["statusCode"], 200)

    def test_empty_query_returns_400(self):
        from querier import handler
        resp = handler.lambda_handler({"body": '{"query": ""}'}, {})
        self.assertEqual(resp["statusCode"], 400)


class TestChunking(unittest.TestCase):
    def test_chunk_text(self):
        from indexer.handler import chunk_text
        text   = "A" * 1200
        chunks = chunk_text(text, chunk_size=500, overlap=50)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLessEqual(len(c), 500)


if __name__ == "__main__":
    unittest.main()
