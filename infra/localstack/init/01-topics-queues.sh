#!/usr/bin/env bash
# LocalStack bootstrap: one SNS topic per event type, one SQS queue (+ dead-letter queue) per
# consumer, subscriptions per the spec's event flow. Mirrors what CDK creates on AWS (phase 6).
set -euo pipefail
REGION=us-east-1
ACCOUNT=000000000000   # LocalStack's fixed account id

for topic in analysis-completed prices-updated company-added fundamentals-updated filing-added \
             metrics-computed validation-completed \
             document-uploaded document-ready document-failed document-facts_extracted; do
  awslocal sns create-topic --name "$topic" --region "$REGION" >/dev/null
done

make_queue() {  # name -> creates name + name-dlq with redrive after 5 receives
  local q="$1"
  awslocal sqs create-queue --queue-name "${q}-dlq" --region "$REGION" >/dev/null
  local dlq_arn="arn:aws:sqs:${REGION}:${ACCOUNT}:${q}-dlq"
  awslocal sqs create-queue --queue-name "$q" --region "$REGION" \
    --attributes "{\"RedrivePolicy\":\"{\\\"deadLetterTargetArn\\\":\\\"${dlq_arn}\\\",\\\"maxReceiveCount\\\":\\\"5\\\"}\"}" >/dev/null
}

subscribe() {  # topic queue
  awslocal sns subscribe --region "$REGION" \
    --topic-arn "arn:aws:sns:${REGION}:${ACCOUNT}:$1" --protocol sqs \
    --notification-endpoint "arn:aws:sqs:${REGION}:${ACCOUNT}:$2" \
    --attributes RawMessageDelivery=true >/dev/null
}

make_queue analytics-events
make_queue validation-events
make_queue gateway-events
make_queue documents-events

subscribe prices-updated analytics-events
subscribe fundamentals-updated analytics-events
subscribe metrics-computed validation-events
subscribe validation-completed gateway-events
subscribe document-uploaded documents-events

# uploaded PDFs (KMS-encrypted bucket on AWS; plain bucket in LocalStack)
awslocal s3 mb s3://documents --region "$REGION" >/dev/null

echo "localstack: topics and queues ready"
