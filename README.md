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

### IAM permissions needed for the deploying principal

```
cloudformation:*, lambda:*, iam:*, apigateway:*, aoss:*, s3:GetObject, s3:PutObject, logs:*,
aws-marketplace:Subscribe, aws-marketplace:Unsubscribe, aws-marketplace:ViewSubscriptions
```

### Bedrock model access (no manual enable step needed as of late 2025)

As of late 2025, Amazon Bedrock automatically subscribes your account to foundation models
on first invocation — there is no longer a "Model access" dashboard to click through.

**Titan Embeddings** (`amazon.titan-embed-text-v1`) — Amazon's own model, zero setup needed.
Just invoke it; works immediately as long as your IAM role has `bedrock:InvokeModel`.

**Claude 3 Sonnet** (`anthropic.claude-3-sonnet-20240229-v1:0`) — Anthropic model, requires
two one-time steps:

#### Step 1 — IAM: allow AWS Marketplace subscription

Attach this to the IAM role/user you use to deploy and invoke Bedrock
(the Lambda execution role in `rag-stack.yaml` already includes `bedrock:InvokeModel`; the
Marketplace permissions are needed on your *personal* deploying identity or the Lambda role
for the first invocation to auto-subscribe):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": [
      "aws-marketplace:Subscribe",
      "aws-marketplace:Unsubscribe",
      "aws-marketplace:ViewSubscriptions"
    ],
    "Resource": "*"
  }]
}
```

Or simply attach the AWS-managed **`AmazonBedrockFullAccess`** policy — it covers everything.

> **Enterprise / AWS Organizations note:** If an SCP blocks `aws-marketplace:Subscribe`
> in your account (common at JPMC and other large orgs), raise a request with your
> cloud platform team to allow it for the Bedrock account. Once one identity in the
> org subscribes, all other accounts in the org inherit access automatically.

#### Step 2 — Anthropic First-Time Use (FTU) form (once per AWS Org)

Anthropic requires a one-time use-case declaration before Claude can be invoked.
Submit it via the console **or** CLI — access is granted immediately after submission.

**Console (easiest):**
1. Open [console.aws.amazon.com/bedrock](https://console.aws.amazon.com/bedrock)
2. Left sidebar → **Model catalog** → search **Claude 3 Sonnet** → click it
3. Click **"View in playground"** — this surfaces the FTU form
4. Fill in company name, website, industry, intended use case → **Submit**
5. Access is active immediately — no waiting period

**CLI:**
```bash
# 1. Get the offer token
aws bedrock list-foundation-model-agreement-offers \
  --model-id anthropic.claude-3-sonnet-20240229-v1:0 \
  --offer-type ALL

# 2. Submit the FTU form (edit the values to match your org)
aws bedrock put-use-case-for-model-access \
  --form-data '{
    "companyName": "Your Company",
    "companyWebsite": "https://yourcompany.com",
    "intendedUsers": "1",
    "industryOption": "financial_services",
    "useCases": "RAG-based internal knowledge retrieval using OpenSearch Serverless"
  }'
```

#### Step 3 — Verify both models work

```bash
# Titan Embeddings
aws bedrock-runtime invoke-model \
  --model-id amazon.titan-embed-text-v1 \
  --content-type application/json \
  --accept application/json \
  --body '{"inputText":"hello world"}' \
  --region us-east-1 /tmp/titan-test.json && echo "Titan OK"

# Claude 3 Sonnet
aws bedrock-runtime invoke-model \
  --model-id anthropic.claude-3-sonnet-20240229-v1:0 \
  --content-type application/json \
  --accept application/json \
  --body '{"anthropic_version":"bedrock-2023-05-31","max_tokens":20,"messages":[{"role":"user","content":"ping"}]}' \
  --region us-east-1 /tmp/claude-test.json && echo "Claude OK"
```

If both print `OK` → run `deploy.sh`. If you get `AccessDeniedException` on Claude,
the FTU form in Step 2 was not yet submitted.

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
