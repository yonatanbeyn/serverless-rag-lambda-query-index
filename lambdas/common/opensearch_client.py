"""
common/opensearch_client.py
Shared helper — creates a SigV4-signed OpenSearch Serverless client.
"""

import os
import boto3
from opensearchpy import OpenSearch, RequestsHttpConnection
from requests_aws4auth import AWS4Auth


def get_os_client() -> OpenSearch:
    """Return a signed OpenSearch client pointing at the AOSS collection."""
    endpoint = os.environ["COLLECTION_ENDPOINT"]
    # Strip protocol prefix if present
    host = endpoint.replace("https://", "").replace("http://", "")
    region = os.environ.get("REGION", os.environ.get("AWS_DEFAULT_REGION", "us-east-1"))

    credentials = boto3.Session().get_credentials()
    awsauth = AWS4Auth(
        credentials.access_key,
        credentials.secret_key,
        region,
        "aoss",
        session_token=credentials.token,
    )

    client = OpenSearch(
        hosts=[{"host": host, "port": 443}],
        http_auth=awsauth,
        use_ssl=True,
        verify_certs=True,
        connection_class=RequestsHttpConnection,
        timeout=30,
    )
    return client
