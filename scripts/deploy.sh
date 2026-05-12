#!/usr/bin/env bash
# =============================================================================
# deploy.sh  —  Build Lambda ZIPs and deploy the CloudFormation stack
# =============================================================================
# Usage:
#   chmod +x scripts/deploy.sh
#   ./scripts/deploy.sh [--stack-name my-rag] [--region us-east-1] [--bucket my-bucket]
#
# Prerequisites:
#   • AWS CLI v2 configured with credentials that have CloudFormation, IAM,
#     Lambda, OpenSearch Serverless, API Gateway, S3, and Bedrock permissions.
#   • Python 3.12 + pip  (for building the Lambda packages)
#   • An existing S3 bucket for Lambda artifact upload (or create one below)
# =============================================================================
set -euo pipefail

# ── Defaults (override via CLI flags) ──────────────────────────────────────
STACK_NAME="${STACK_NAME:-serverless-rag-stack}"
REGION="${REGION:-us-east-1}"
S3_BUCKET="${S3_BUCKET:-}"          # Must be set or passed via --bucket
COLLECTION_NAME="${COLLECTION_NAME:-rag-vectors}"
INDEX_NAME="${INDEX_NAME:-rag-index}"
LLM_MODEL="${LLM_MODEL:-anthropic.claude-3-sonnet-20240229-v1:0}"

# ── Parse CLI flags ────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
  case "$1" in
    --stack-name) STACK_NAME="$2"; shift 2 ;;
    --region)     REGION="$2";     shift 2 ;;
    --bucket)     S3_BUCKET="$2";  shift 2 ;;
    --llm-model)  LLM_MODEL="$2";  shift 2 ;;
    *) echo "Unknown flag: $1"; exit 1 ;;
  esac
done

if [[ -z "$S3_BUCKET" ]]; then
  echo "ERROR: Provide an S3 bucket via --bucket <name> or \$S3_BUCKET env var."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BUILD_DIR="$PROJECT_ROOT/.build"

echo "============================================================"
echo "  Serverless RAG — Deploy"
echo "  Stack   : $STACK_NAME"
echo "  Region  : $REGION"
echo "  S3 Bucket: $S3_BUCKET"
echo "============================================================"

# ── Step 1: Install dependencies into a shared vendor dir ─────────────────
echo ""
echo "[1/4] Installing Lambda dependencies..."
VENDOR_DIR="$BUILD_DIR/vendor"
rm -rf "$VENDOR_DIR" && mkdir -p "$VENDOR_DIR"
pip install \
  --quiet \
  --target "$VENDOR_DIR" \
  -r "$PROJECT_ROOT/lambdas/requirements.txt"

# ── Step 2: Package Indexer Lambda ────────────────────────────────────────
echo ""
echo "[2/4] Packaging Lambda functions..."

package_lambda() {
  local NAME="$1"
  local SRC_DIR="$PROJECT_ROOT/lambdas/$NAME"
  local ZIP_PATH="$BUILD_DIR/${NAME}.zip"

  rm -f "$ZIP_PATH"
  # Add vendor packages
  cd "$VENDOR_DIR"
  zip -qr "$ZIP_PATH" .
  # Add common helpers
  cd "$PROJECT_ROOT/lambdas"
  zip -qr "$ZIP_PATH" common/
  # Add the function handler
  cd "$SRC_DIR"
  zip -qr "$ZIP_PATH" handler.py
  echo "  ✓ $NAME.zip — $(du -sh "$ZIP_PATH" | cut -f1)"
}

mkdir -p "$BUILD_DIR"
package_lambda indexer
package_lambda querier

# ── Step 3: Upload ZIPs to S3 ─────────────────────────────────────────────
echo ""
echo "[3/4] Uploading artifacts to s3://$S3_BUCKET/rag-lambdas/ ..."

S3_PREFIX="rag-lambdas/$(date +%Y%m%d%H%M%S)"

aws s3 cp "$BUILD_DIR/indexer.zip" "s3://$S3_BUCKET/$S3_PREFIX/indexer.zip" \
  --region "$REGION" --quiet
aws s3 cp "$BUILD_DIR/querier.zip" "s3://$S3_BUCKET/$S3_PREFIX/querier.zip" \
  --region "$REGION" --quiet

echo "  ✓ Uploaded to s3://$S3_BUCKET/$S3_PREFIX/"

# ── Step 4: Deploy / Update CloudFormation stack ───────────────────────────
echo ""
echo "[4/4] Deploying CloudFormation stack '$STACK_NAME' ..."

CFN_TEMPLATE="$PROJECT_ROOT/cloudformation/rag-stack.yaml"

aws cloudformation deploy \
  --region "$REGION" \
  --stack-name "$STACK_NAME" \
  --template-file "$CFN_TEMPLATE" \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    CollectionName="$COLLECTION_NAME" \
    IndexName="$INDEX_NAME" \
    LLMModel="$LLM_MODEL" \
  --no-fail-on-empty-changeset

echo ""
echo "  ✓ Stack deployed. Updating Lambda code from S3..."

# Update Lambda code (CFN inline placeholder → real code)
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

aws lambda update-function-code \
  --function-name "${STACK_NAME}-indexer" \
  --s3-bucket "$S3_BUCKET" \
  --s3-key "$S3_PREFIX/indexer.zip" \
  --region "$REGION" --output text --query 'FunctionName' | xargs -I{} echo "  ✓ Updated: {}"

aws lambda update-function-code \
  --function-name "${STACK_NAME}-querier" \
  --s3-bucket "$S3_BUCKET" \
  --s3-key "$S3_PREFIX/querier.zip" \
  --region "$REGION" --output text --query 'FunctionName' | xargs -I{} echo "  ✓ Updated: {}"

# ── Print outputs ──────────────────────────────────────────────────────────
echo ""
echo "============================================================"
echo "  Stack Outputs"
echo "============================================================"
aws cloudformation describe-stacks \
  --stack-name "$STACK_NAME" \
  --region "$REGION" \
  --query "Stacks[0].Outputs[*].[OutputKey,OutputValue]" \
  --output table

echo ""
echo "✅  Deployment complete!"
echo ""
echo "Quick test:"
echo "  API_URL=\$(aws cloudformation describe-stacks --stack-name $STACK_NAME \\"
echo "    --region $REGION --query \"Stacks[0].Outputs[?OutputKey=='ApiEndpoint'].OutputValue\" \\"
echo "    --output text)"
echo ""
echo "  # Index a document:"
echo "  curl -X POST \$API_URL/index \\"
echo "    -H 'Content-Type: application/json' \\"
echo "    -d '{\"text\": \"AWS Lambda runs code without servers.\", \"doc_type\": \"aws_docs\"}'"
echo ""
echo "  # Query:"
echo "  curl -X POST \$API_URL/query \\"
echo "    -H 'Content-Type: application/json' \\"
echo "    -d '{\"query\": \"How does Lambda work?\", \"mode\": \"rag\"}'"
