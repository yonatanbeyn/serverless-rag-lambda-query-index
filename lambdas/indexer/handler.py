"""
lambdas/indexer/handler.py

Indexer Lambda
--------------
Receives a document (plain text or list of texts) via API Gateway, splits it
into chunks, calls Amazon Titan to get vector embeddings, and upserts them
into an OpenSearch Serverless (AOSS) vector index.

Expected request body (JSON):
  {
    "text": "Full document text...",       # single document
    // OR
    "documents": ["chunk 1", "chunk 2"],  # pre-chunked list
    "doc_type": "product_manual",         # optional metadata tag
    "chunk_size": 500,                    # optional, chars per chunk (default 500)
    "chunk_overlap": 50                   # optional, overlap chars (default 50)
  }

Response:
  { "indexed": <int>, "index": "<index_name>" }
"""

import json
import logging
import os
import sys
import uuid

import boto3

# Allow importing from the common/ sibling package when running locally
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.opensearch_client import get_os_client

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# ── Environment variables ──────────────────────────────────────────────────
INDEX_NAME      = os.environ.get("INDEX_NAME", "rag-index")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "amazon.titan-embed-text-v1")
REGION          = os.environ.get("REGION", os.environ.get("AWS_DEFAULT_REGION", "us-east-1"))

bedrock = boto3.client("bedrock-runtime", region_name=REGION)


# ── Chunking ───────────────────────────────────────────────────────────────
def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> list[str]:
    """Split *text* into overlapping character-level chunks."""
    chunks = []
    start = 0
    text = text.strip()
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end].strip())
        start += chunk_size - overlap
    return [c for c in chunks if c]  # drop empty


# ── Embedding generation ───────────────────────────────────────────────────
def embed(text: str) -> list[float]:
    """Call Amazon Titan Embeddings and return the embedding vector."""
    response = bedrock.invoke_model(
        body=json.dumps({"inputText": text}),
        modelId=EMBEDDING_MODEL,
        accept="application/json",
        contentType="application/json",
    )
    result = json.loads(response["body"].read())
    return result["embedding"]


# ── Index creation (idempotent) ────────────────────────────────────────────
def ensure_index(os_client, dims: int = 1536) -> None:
    """Create the kNN index if it does not already exist."""
    if os_client.indices.exists(index=INDEX_NAME):
        return

    mapping = {
        "settings": {
            "index": {
                "knn": True,
                "knn.algo_param.ef_search": 512,
            }
        },
        "mappings": {
            "properties": {
                "embedding": {
                    "type": "knn_vector",
                    "dimension": dims,
                    "method": {
                        "name": "hnsw",
                        "space_type": "cosinesimil",
                        "engine": "nmslib",
                        "parameters": {"ef_construction": 512, "m": 16},
                    },
                },
                "text":     {"type": "text"},
                "doc_type": {"type": "keyword"},
                "chunk_id": {"type": "keyword"},
            }
        },
    }
    os_client.indices.create(index=INDEX_NAME, body=mapping)
    logger.info("Created index: %s", INDEX_NAME)


# ── Main handler ───────────────────────────────────────────────────────────
def lambda_handler(event, context):
    try:
        body = json.loads(event.get("body") or "{}")

        doc_type   = body.get("doc_type", "general")
        chunk_size = int(body.get("chunk_size", 500))
        overlap    = int(body.get("chunk_overlap", 50))

        # Collect raw chunks
        if "documents" in body:
            chunks = body["documents"]
        elif "text" in body:
            chunks = chunk_text(body["text"], chunk_size, overlap)
        else:
            return _resp(400, {"error": "Provide 'text' or 'documents' in the request body."})

        if not chunks:
            return _resp(400, {"error": "No text content to index."})

        os_client = get_os_client()

        # Determine embedding dimension from first chunk
        first_emb = embed(chunks[0])
        ensure_index(os_client, dims=len(first_emb))

        # Bulk upsert
        bulk_body = []
        for i, chunk in enumerate(chunks):
            emb = embed(chunk) if i > 0 else first_emb
            doc_id = str(uuid.uuid4())
            bulk_body.append({"index": {"_index": INDEX_NAME, "_id": doc_id}})
            bulk_body.append({
                "text":      chunk,
                "doc_type":  doc_type,
                "chunk_id":  f"{doc_type}-{i}",
                "embedding": emb,
            })

        response = os_client.bulk(body=bulk_body)
        errors   = [item for item in response["items"] if "error" in item.get("index", {})]
        if errors:
            logger.warning("Bulk index errors: %s", errors)

        logger.info("Indexed %d chunks into '%s'", len(chunks), INDEX_NAME)
        return _resp(200, {"indexed": len(chunks), "index": INDEX_NAME, "errors": len(errors)})

    except Exception as exc:
        logger.exception("Indexer error")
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
