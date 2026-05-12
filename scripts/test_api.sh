#!/usr/bin/env bash
# test_api.sh — End-to-end smoke test for the RAG API
# Usage: API_URL=https://xxx.execute-api.us-east-1.amazonaws.com/prod ./test_api.sh

set -euo pipefail
API_URL="${API_URL:?Set the API_URL env variable}"

echo "============================================================"
echo "  RAG API Smoke Test"
echo "  API: $API_URL"
echo "============================================================"

# ── 1. Index sample documents ─────────────────────────────────────────────
echo ""
echo "[1] Indexing sample documents..."
curl -s -X POST "$API_URL/index" \
  -H "Content-Type: application/json" \
  -d '{
    "doc_type": "aws_docs",
    "documents": [
      "AWS Lambda is a serverless compute service that runs your code in response to events and automatically manages the underlying compute resources. Lambda runs your code on a high-availability compute infrastructure and performs all of the administration of the compute resources.",
      "Amazon OpenSearch Serverless is a serverless option in Amazon OpenSearch Service. As a developer, you can use OpenSearch Serverless to run petabyte-scale workloads without configuring, managing, and scaling OpenSearch clusters.",
      "Amazon Bedrock is a fully managed service that offers a choice of high-performing foundation models from leading AI companies like AI21 Labs, Anthropic, Cohere, Meta, Mistral AI, Stability AI, and Amazon via a single API.",
      "Retrieval Augmented Generation (RAG) is a technique that augments LLM responses with information from external knowledge sources. RAG enables LLMs to access up-to-date information and domain-specific knowledge.",
      "Amazon Titan Embeddings is an embeddings model that supports 1,536 dimensions and is optimized for text similarity. It is available via the Amazon Bedrock API without managing any infrastructure."
    ]
  }' | python3 -m json.tool

# ── 2. RAG query ──────────────────────────────────────────────────────────
echo ""
echo "[2] RAG query: 'What is Amazon Bedrock?'"
curl -s -X POST "$API_URL/query" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "What is Amazon Bedrock and which models does it support?",
    "mode": "rag",
    "top_k": 3
  }' | python3 -m json.tool

# ── 3. Sentiment analysis ─────────────────────────────────────────────────
echo ""
echo "[3] Sentiment analysis..."
curl -s -X POST "$API_URL/query" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "I absolutely love this product! It exceeded all my expectations and the customer support was fantastic.",
    "mode": "sentiment"
  }' | python3 -m json.tool

# ── 4. PII detection & redaction ─────────────────────────────────────────
echo ""
echo "[4] PII detection & redaction..."
curl -s -X POST "$API_URL/query" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "My name is John Smith and my email is john.smith@example.com. My SSN is 123-45-6789 and I live at 123 Main St, Springfield, IL 62701.",
    "mode": "pii"
  }' | python3 -m json.tool

# ── 5. Multi-lingual translation ──────────────────────────────────────────
echo ""
echo "[5] Translation to Spanish..."
curl -s -X POST "$API_URL/query" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "AWS Lambda allows you to run code without provisioning or managing servers.",
    "mode": "translate",
    "language": "Spanish"
  }' | python3 -m json.tool

echo ""
echo "✅  Smoke test complete!"
