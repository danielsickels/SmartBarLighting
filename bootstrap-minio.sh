#!/bin/sh
set -eu
bucket=$MINIO_BUCKET_NAME
case "$bucket" in
    ''|*[!a-z0-9.-]*) echo "Invalid photo bucket name." >&2; exit 1 ;;
esac
if [ "$MINIO_ROOT_USER" = "$MINIO_ACCESS_KEY" ] || [ "$MINIO_ROOT_PASSWORD" = "$MINIO_SECRET_KEY" ] ||
   [ "$MINIO_ROOT_PASSWORD" = minioadmin ] || [ "$MINIO_SECRET_KEY" = minioadmin ]; then
    echo "Use separate administrator and photo credentials and replace the default passwords." >&2
    exit 1
fi

attempt=0
until mc alias set smartbar http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null && mc ready smartbar; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 30 ]; then
        echo "MinIO did not become ready with the configured administrator credentials." >&2
        exit 1
    fi
    sleep 2
done

# This is the application's dedicated photo bucket. Also remove the anonymous
# read policy installed by older SmartBar releases when reusing its volume.
mc mb --ignore-existing "smartbar/$bucket"
mc anonymous set none "smartbar/$bucket"

policy="smartbar-photos-$bucket"
cat > /tmp/photo-policy.json <<POLICY
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect":"Allow","Action":["s3:GetBucketLocation","s3:ListBucket"],"Resource":["arn:aws:s3:::$bucket"]},
    {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject","s3:AbortMultipartUpload"],"Resource":["arn:aws:s3:::$bucket/bottles/*"]}
  ]
}
POLICY
mc admin policy create smartbar "$policy" /tmp/photo-policy.json
mc admin user add smartbar "$MINIO_ACCESS_KEY" "$MINIO_SECRET_KEY"
if ! result=$(mc admin policy attach smartbar "$policy" --user "$MINIO_ACCESS_KEY" 2>&1); then
    case "$result" in
        *"no net effect"*|*"already attached"*) ;;
        *) echo "$result" >&2; exit 1 ;;
    esac
fi
