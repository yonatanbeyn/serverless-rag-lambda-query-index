# Serverless RAG — OpenSearch Serverless + Amazon Bedrock Claude

End-to-end serverless Retrieval Augmented Generation (RAG) workflow based on the
[AWS Big Data Blog post](https://aws.amazon.com/blogs/big-data/build-scalable-and-serverless-rag-workflows-with-a-vector-engine-for-amazon-opensearch-serverless-and-amazon-bedrock-claude-models/).

---

## Architecture

```
 Client
   │  POST /index                         POST /query
   ▼                                        ▼
API Gateway ──► Indexer Lambda          API Gateway ──► Querier Lambda
                    │                                        │
          ┌─────────▼──────────┐              ┌─────────────▼───────────┐
          │  Amazon Bedrock    │              │   Amazon Bedrock         │
          │  Titan Embeddings  │              │   Titan Embeddings       │
          └─────────┬──────────┘              └─────────────┬───────────┘
                    │ vectors                               │ query vector
          ┌─────────▼──────────┐              ┌─────────────▼───────────┐
          │ OpenSearch         │◄─── kNN ─────│ OpenSearch Serverless   │
          │ Serverless (AOSS)  │              │ (top-k retrieval)        │
          └────────────────────┘              └─────────────┬───────────┘
                                                            │ context docs
                                              ┌─────────────▼───────────┐
                                              │ Amazon Bedrock           │
                                              │ Anthropic Claude         │
                                              └─────────────────────────┘
```

### Query Modes

| Mode        | Description                                              |
|-------------|----------------------------------------------------------|
| `rag`       | Semantic search + Claude answer grounded in your docs    |
| `sentiment` | Positive / Negative / Neutral classification             |
| `pii`       | Detect and redact PII (names, SSN, email, phone, …)      |
| `translate` | Translate text into any language Claude supports         |

---

## Prerequisites

| Requirement | Notes |
|-------------|-------|
| AWS CLI v2  | Configured with credentials |
| Python 3.12 | For packaging Lambda ZIPs |
| S3 Bucket   | Any bucket in the target region |
| Bedrock model access | Enable **Titan Embeddings v1** and **Claude 3 Sonnet** in the [Bedrock console](https://console.aws.amazon.com/bedrock/home#/modelaccess) |

### IAM permissions needed for the deploying principal

```
cloudformation:*, lambda:*, iam:*, apigateway:*, aoss:*, s3:GetObject, s3:PutObject, logs:*
```

---

## Project Layout

```
serverless-rag-project/
├── cloudformation/
│   └── rag-stack.yaml          # Full CloudFormation template
├── lambdas/
│   ├── requirements.txt        # opensearch-py, requests-aws4auth
│   ├── common/
│   │   └── opensearch_client.py  # SigV4-signed AOSS client
│   ├── indexer/
│   │   └── handler.py          # Chunk → Embed → Index
│   └── querier/
│       └── handler.py          # Embed query → kNN search → Claude
├── scripts/
│   ├── deploy.sh               # Build ZIPs, upload, deploy CFN
│   ├── teardown.sh             # Delete the stack
│   └── test_api.sh             # cURL smoke tests
└── tests/
    └── test_handlers_local.py  # Unit tests (no AWS required)
```

---

## Quick Start

### 1. Clone / unzip the project

```bash
cd serverless-rag-project
```

### 2. Enable Bedrock models

In the AWS Console → **Amazon Bedrock → Model access**, enable:
- `Amazon Titan Embeddings Text v1`
- `Anthropic Claude 3 Sonnet`

### 3. Deploy

```bash
chmod +x scripts/deploy.sh scripts/teardown.sh scripts/test_api.sh

./scripts/deploy.sh \
  --stack-name  serverless-rag-stack \
  --region      us-east-1 \
  --bucket      my-deployment-bucket
```

The script will:
1. `pip install` Lambda dependencies into a local vendor dir
2. Package `indexer.zip` and `querier.zip`
3. Upload ZIPs to S3
4. Deploy the CloudFormation stack (AOSS collection, Lambdas, API Gateway, IAM)
5. Update Lambda code from S3
6. Print the API endpoint

> **Note:** OpenSearch Serverless takes ~5–10 minutes to provision the first
> time. The first index request may time out — retry after a minute.

### 4. Run smoke tests

```bash
export API_URL=$(aws cloudformation describe-stacks \
  --stack-name serverless-rag-stack \
  --query "Stacks[0].Outputs[?OutputKey=='ApiEndpoint'].OutputValue" \
  --output text)

./scripts/test_api.sh
```

---

## API Reference

### POST /index

Index a document into the vector store.

```json
{
  "text": "Full text of the document...",
  "doc_type": "product_manual",
  "chunk_size": 500,
  "chunk_overlap": 50
}
```

Or pre-chunked:

```json
{
  "documents": ["chunk one", "chunk two"],
  "doc_type": "support_articles"
}
```

**Response:**
```json
{ "indexed": 4, "index": "rag-index", "errors": 0 }
```

---

### POST /query

```json
{
  "query": "What is the return policy for electronics?",
  "mode": "rag",
  "top_k": 5
}
```

**Modes:**

```json
// Sentiment analysis
{ "query": "I love this product!", "mode": "sentiment" }

// PII redaction
{ "query": "My name is John Smith, SSN 123-45-6789", "mode": "pii" }

// Translation
{ "query": "Hello, how are you?", "mode": "translate", "language": "French" }
```

**Response:**
```json
{
  "answer": "Claude's response...",
  "mode": "rag",
  "sources": [
    { "text": "Relevant chunk...", "doc_type": "product_manual" }
  ]
}
```

---

## CloudFormation Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `CollectionName` | `rag-vectors` | AOSS collection name (lowercase) |
| `IndexName` | `rag-index` | OpenSearch index name |
| `EmbeddingModel` | `amazon.titan-embed-text-v1` | Bedrock embedding model |
| `LLMModel` | `anthropic.claude-3-sonnet-20240229-v1:0` | Claude model |
| `LambdaMemoryMB` | `512` | Lambda memory (128–3008) |
| `LambdaTimeoutSeconds` | `60` | Lambda timeout |
| `LogRetentionDays` | `14` | CloudWatch log retention |

---

## Local Testing (no AWS)

```bash
pip install pytest moto[all]
pytest tests/
```

---

## Cost Estimate

| Service | Free tier / notes |
|---------|-------------------|
| OpenSearch Serverless | Minimum 4 OCUs (~$700/month if always on) |
| Lambda | 1M free requests/month |
| API Gateway | 1M free requests/month |
| Bedrock (Titan Embeddings) | Pay per token |
| Bedrock (Claude 3 Sonnet) | Pay per input/output token |

> **Tip:** Delete the stack when not in use — AOSS is the primary cost driver.

---

## Cleanup

```bash
./scripts/teardown.sh --stack-name serverless-rag-stack --region us-east-1
```

This deletes both CloudFormation stacks. S3 artifacts are NOT deleted automatically.
