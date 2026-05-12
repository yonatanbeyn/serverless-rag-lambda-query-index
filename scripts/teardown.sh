#!/usr/bin/env bash
# teardown.sh — Remove the CloudFormation stacks and S3 artifacts
set -euo pipefail

STACK_NAME="${STACK_NAME:-serverless-rag-stack}"
REGION="${REGION:-us-east-1}"

echo "Deleting stack: $STACK_NAME in $REGION ..."
aws cloudformation delete-stack \
  --stack-name "$STACK_NAME" \
  --region "$REGION"

echo "Waiting for deletion to complete..."
aws cloudformation wait stack-delete-complete \
  --stack-name "$STACK_NAME" \
  --region "$REGION"

echo "✅  Stack $STACK_NAME deleted."
