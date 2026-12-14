"""Exercise signed S3 using the pinned AWS SDK, with automatic retries disabled."""

import hashlib
import json
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

import boto3
from botocore.auth import S3SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from botocore.credentials import Credentials

request = json.load(sys.stdin)
config = Config(signature_version="s3v4", s3={"addressing_style": "path"},
                retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=15)


def client(access=None, secret=None):
    return boto3.client("s3", endpoint_url=request["endpoint"], region_name="us-east-1",
                        aws_access_key_id=access or request["access"],
                        aws_secret_access_key=secret or request["secret"],
                        verify="/tls/ca.crt", config=config)


def admin(action, method, parameters, body=b""):
    url = request["endpoint"] + "/rustfs/admin/v3/" + action
    if parameters:
        url += "?" + urllib.parse.urlencode(parameters)
    signed = AWSRequest(method=method, url=url, data=body,
                        headers={"Content-Type": "application/json"})
    S3SigV4Auth(Credentials(request["access"], request["secret"]), "s3", "us-east-1").add_auth(signed)
    native = urllib.request.Request(url, data=body, method=method, headers=dict(signed.headers))
    with urllib.request.urlopen(native, context=ssl.create_default_context(cafile="/tls/ca.crt"), timeout=15) as result:
        return result.read()


def payload(index):
    body = hashlib.sha256(str(index).encode()).digest() * 8192
    return body + b"-upgraded" if index == 0 and request.get("rewritten") else body


s3 = client()
bucket = "qualification-data"
mode = request["mode"]
if mode == "create":
    s3.create_bucket(Bucket=bucket)
    for index in range(24):
        s3.put_object(Bucket=bucket, Key=f"object-{index}", Body=payload(index))
    upload = s3.create_multipart_upload(Bucket=bucket, Key="multipart")
    parts = []
    for number, body in [(1, b"a" * 5 * 1024 * 1024), (2, b"b" * 1024 * 1024)]:
        value = s3.upload_part(Bucket=bucket, Key="multipart", UploadId=upload["UploadId"], PartNumber=number, Body=body)
        parts.append({"ETag": value["ETag"], "PartNumber": number})
    s3.complete_multipart_upload(Bucket=bucket, Key="multipart", UploadId=upload["UploadId"], MultipartUpload={"Parts": parts})
elif mode == "degraded":
    for index in range(24, 32):
        s3.put_object(Bucket=bucket, Key=f"object-{index}", Body=payload(index))
elif mode == "rewrite":
    request["rewritten"] = True
    s3.put_object(Bucket=bucket, Key="object-0", Body=payload(0))
elif mode == "tenant_read":
    tenant = client("qualification-tenant", request["tenant_secret"])
    if tenant.get_object(Bucket=bucket, Key="object-0")["Body"].read() != payload(0):
        raise ValueError("Tenant credentials or persisted bytes changed during upgrade")
elif mode == "read":
    for index in range(request.get("count", 24)):
        body = s3.get_object(Bucket=bucket, Key=f"object-{index}")["Body"].read()
        if body != payload(index):
            raise ValueError(f"Object bytes differ: {index}")
    multipart = s3.get_object(Bucket=bucket, Key="multipart")["Body"].read()
    if multipart != b"a" * 5 * 1024 * 1024 + b"b" * 1024 * 1024:
        raise ValueError("Multipart object bytes differ")
elif mode == "iam":
    tenant, secret = "qualification-tenant", request["tenant_secret"]
    policy = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": ["s3:*"],
                          "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"]}]}).encode()
    admin("add-user", "PUT", {"accessKey": tenant}, json.dumps({"secretKey": secret, "status": "enabled"}).encode())
    admin("add-canned-policy", "PUT", {"name": tenant}, policy)
    admin("set-user-or-group-policy", "PUT", {"policyName": tenant, "userOrGroup": tenant, "isGroup": "false"})
    tenant_client = client(tenant, secret)
    if tenant_client.get_object(Bucket=bucket, Key="object-0")["Body"].read() != payload(0):
        raise ValueError("Tenant cannot read its own bucket")
    s3.create_bucket(Bucket="qualification-private")
    try:
        tenant_client.list_objects_v2(Bucket="qualification-private")
    except tenant_client.exceptions.ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 403:
            raise
    else:
        raise ValueError("Tenant escaped its bucket policy")
    s3.delete_bucket(Bucket="qualification-private")
    try:
        client("invalid-access-key", "invalid-secret-key").list_buckets()
    except s3.exceptions.ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 403:
            raise
    else:
        raise ValueError("Invalid credentials were accepted")
elif mode in {"delete", "delete_objects"}:
    pages = s3.get_paginator("list_objects_v2")
    keys = [row["Key"] for page in pages.paginate(Bucket=bucket) for row in page.get("Contents", [])]
    expected = {f"object-{i}" for i in range(request.get("count", 24))} | {"multipart"}
    if set(keys) != expected or len(keys) != len(expected):
        raise ValueError(f"Native listing differs from written objects before deletion: {keys}")
    for key in keys:
        s3.delete_object(Bucket=bucket, Key=key)
    remaining = [row["Key"] for page in pages.paginate(Bucket=bucket) for row in page.get("Contents", [])]
    if remaining:
        raise ValueError(f"Objects remain after acknowledged deletion: {remaining}")
    if mode == "delete":
        try:
            s3.delete_bucket(Bucket=bucket)
        except s3.exceptions.ClientError as error:
            raise RuntimeError(f"Bucket deletion failed after {len(keys)} acknowledged object deletions and an empty native listing") from error
elif mode == "blocked_bucket_delete":
    try:
        s3.delete_bucket(Bucket=bucket)
    except s3.exceptions.ClientError as error:
        if (error.response["Error"]["Code"] != "BucketNotEmpty"
                or error.response["ResponseMetadata"]["HTTPStatusCode"] != 409):
            raise
    else:
        raise ValueError("Degraded bucket deletion did not retain the required commit receipts")
elif mode == "delete_bucket":
    s3.delete_bucket(Bucket=bucket)
else:
    raise ValueError("Unknown qualification operation")
print(json.dumps({"operation": mode, "passed": True}))
