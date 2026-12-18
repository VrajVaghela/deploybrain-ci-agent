#!/bin/sh
# Create the archive bucket as soon as LocalStack is ready.
awslocal s3 mb "s3://${S3_BUCKET:-deploybrain-logs}"
