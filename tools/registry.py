"""Authenticated GHCR inventory; distinguish a missing package from an outage."""

import base64
import json
import os
import re
import urllib.error
import urllib.parse

from .network import fetch, github_headers

NAME = "carvvf/rustfs-docker"
IMAGE = "ghcr.io/" + NAME
TAGS_PATH = f"/v2/{NAME}/tags/list"


def registry_json(url, authorization):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "ghcr.io":
        raise ValueError("Registry credentials may only be sent to ghcr.io")
    body, headers = fetch(url, {"Authorization": authorization, "Accept": "application/json"})
    return json.loads(body), headers


def package_tags():
    credential = github_headers().get("Authorization", "").removeprefix("Bearer ")
    if not credential:
        raise ValueError("GHCR tag inventory requires GH_TOKEN/GITHUB_TOKEN or authenticated gh")
    basic = base64.b64encode(f"{os.environ.get('GITHUB_ACTOR', 'carvvf')}:{credential}".encode()).decode()
    query = urllib.parse.urlencode({"service": "ghcr.io", "scope": f"repository:{NAME}:pull"})
    token, _ = registry_json("https://ghcr.io/token?" + query, "Basic " + basic)
    bearer = token.get("token") or token.get("access_token")
    if not isinstance(bearer, str) or not bearer:
        raise ValueError("GHCR returned no access token")
    url, seen, tags = "https://ghcr.io" + TAGS_PATH + "?n=100", set(), []
    while url:
        parsed = urllib.parse.urlsplit(url)
        if parsed.path != TAGS_PATH or url in seen or len(seen) >= 1000:
            raise ValueError("Invalid GHCR tag pagination")
        seen.add(url)
        try:
            page, headers = registry_json(url, "Bearer " + bearer)
        except urllib.error.HTTPError as error:
            if error.code == 404 and len(seen) == 1:
                try:
                    details = json.load(error)
                finally:
                    error.close()
                if {row.get("code") for row in details.get("errors", [])} == {"NAME_UNKNOWN"}:
                    return []
            raise
        values = page.get("tags")
        if page.get("name") != NAME or "tags" not in page or (values is not None and (
                not isinstance(values, list) or not all(isinstance(tag, str) for tag in values))):
            raise ValueError("Malformed GHCR tag listing")
        tags.extend(values or [])
        links = headers.get("Link", "")
        match = re.fullmatch(r'\s*<([^>]+)>;\s*rel="next"\s*', links) if links else None
        if links and not match:
            raise ValueError("Malformed GHCR pagination link")
        url = urllib.parse.urljoin(url, match[1]) if match else ""
    return tags
