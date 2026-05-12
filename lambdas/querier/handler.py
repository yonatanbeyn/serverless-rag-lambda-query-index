"""
lambdas/querier/handler.py

Querier Lambda
--------------
Implements the RAG query path:
  1. Embed the user's query with Amazon Titan.
  2. Retrieve the top-k semantically similar chunks from OpenSearch Serverless.
  3. Augment a prompt with the retrieved context.
  4. Call Anthropic Claude (via Amazon Bedrock) and return the answer.

Expected request body (JSON):
  {
    "query": "What are the return policies for electronics?",
    "mode": "rag",           # "rag" | "sentiment" | "pii" | "translate"
    "language": "Spanish",   # used when mode=translate
    "top_k": 5               # optional, number of docs to retrieve (default: env TOP_K)
  }

Response:
  { "answer": "<LLM response>", "sources": [{"text":"...", "doc_type":"..."}] }
"""

import json
import logging
import os
import sys

import boto3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.opensearch_client import get_os_client

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# ── Environment variables ──────────────────────────────────────────────────
INDEX_NAME      = os.environ.get("INDEX_NAME", "rag-index")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "amazon.titan-embed-text-v1")
LLM_MODEL       = os.environ.get("LLM_MODEL", "anthropic.claude-3-sonnet-20240229-v1:0")
DEFAULT_TOP_K   = int(os.environ.get("TOP_K", "5"))
REGION          = os.environ.get("REGION", os.environ.get("AWS_DEFAULT_REGION", "us-east-1"))

bedrock = boto3.client("bedrock-runtime", region_name=REGION)


# ── Embedding ──────────────────────────────────────────────────────────────
def embed(text: str) -> list[float]:
    response = bedrock.invoke_model(
        body=json.dumps({"inputText": text}),
        modelId=EMBEDDING_MODEL,
        accept="application/json",
        contentType="application/json",
    )
    return json.loads(response["body"].read())["embedding"]


# ── Vector search ──────────────────────────────────────────────────────────
def vector_search(query_embedding: list[float], top_k: int) -> list[dict]:
    """Return top-k documents from AOSS nearest to query_embedding."""
    os_client = get_os_client()
    query = {
        "size": top_k,
        "query": {
            "knn": {
                "embedding": {"vector": query_embedding, "k": top_k}
            }
        },
        "_source": False,
        "fields": ["text", "doc_type", "chunk_id"],
    }
    response  = os_client.search(index=INDEX_NAME, body=query)
    hits      = response["hits"]["hits"]
    results   = []
    for hit in hits:
        fields = hit.get("fields", {})
        results.append({
            "text":     (fields.get("text") or [""])[0],
            "doc_type": (fields.get("doc_type") or ["unknown"])[0],
            "score":    hit.get("_score", 0.0),
        })
    return results


# ── Prompt builders ────────────────────────────────────────────────────────
PROMPT_TEMPLATES = {
    "rag": (
        "You are a helpful assistant. Use ONLY the context provided below to "
        "answer the question. If the answer is not in the context, say 'I don't "
        "have enough information to answer that.'\n\n"
        "Context:\n{context}\n\n"
        "Question: {query}\n\n"
        "Answer:"
    ),
    "sentiment": (
        "Analyse the sentiment of the following text. Classify it as Positive, "
        "Negative, or Neutral, then provide a brief explanation citing specific "
        "phrases that support your classification.\n\n"
        "Text: {query}\n\nSentiment Analysis:"
    ),
    "pii": (
        "Identify and redact all Personally Identifiable Information (PII) in the "
        "text below. Replace each PII item with a descriptive placeholder in "
        "brackets, e.g. [NAME], [EMAIL], [PHONE], [SSN], [CREDIT_CARD], [ADDRESS]. "
        "Return the redacted text followed by a list of what was redacted.\n\n"
        "Text: {query}\n\nRedacted Text:"
    ),
    "translate": (
        "Translate the following text into {language}. Provide only the translation "
        "with no additional commentary.\n\n"
        "Text: {query}\n\nTranslation:"
    ),
}


def build_prompt(query: str, mode: str, context_docs: list[dict], language: str) -> str:
    template = PROMPT_TEMPLATES.get(mode, PROMPT_TEMPLATES["rag"])
    context  = "\n\n".join(
        f"[Source {i+1} | {d['doc_type']}]:\n{d['text']}"
        for i, d in enumerate(context_docs)
    )
    return template.format(query=query, context=context, language=language)


# ── Claude invocation ──────────────────────────────────────────────────────
def call_claude(prompt: str) -> str:
    """Invoke Claude on Bedrock and return the response text."""
    payload = {
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": 1024,
        "messages": [{"role": "user", "content": prompt}],
    }
    response = bedrock.invoke_model(
        body=json.dumps(payload),
        modelId=LLM_MODEL,
        accept="application/json",
        contentType="application/json",
    )
    result = json.loads(response["body"].read())
    return result["content"][0]["text"]


# ── Main handler ───────────────────────────────────────────────────────────
def lambda_handler(event, context):
    try:
        body     = json.loads(event.get("body") or "{}")
        query    = body.get("query", "").strip()
        mode     = body.get("mode", "rag")          # rag | sentiment | pii | translate
        language = body.get("language", "Spanish")
        top_k    = int(body.get("top_k", DEFAULT_TOP_K))

        if not query:
            return _resp(400, {"error": "Provide a non-empty 'query' field."})

        # Retrieval step (only for RAG mode)
        sources = []
        if mode == "rag":
            q_emb   = embed(query)
            sources = vector_search(q_emb, top_k)
            if not sources:
                return _resp(200, {
                    "answer": "No relevant documents found in the knowledge base.",
                    "sources": [],
                })

        prompt = build_prompt(query, mode, sources, language)
        logger.info("Mode: %s | Top-k: %d | Prompt length: %d", mode, top_k, len(prompt))

        answer = call_claude(prompt)

        return _resp(200, {
            "answer":  answer,
            "mode":    mode,
            "sources": [{"text": s["text"], "doc_type": s["doc_type"]} for s in sources],
        })

    except Exception as exc:
        logger.exception("Querier error")
        return _resp(500, {"error": str(exc)})


def _resp(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(body),
    }
