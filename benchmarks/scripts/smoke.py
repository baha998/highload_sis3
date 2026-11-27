#!/usr/bin/env python3
"""Verify the live catalog against its Compose dependencies."""
import argparse
import json
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=f"http://127.0.0.1:{os.getenv('CATALOG_PORT','8080')}")
    parser.add_argument("--search", action="store_true")
    parser.add_argument("--outage", action="store_true", help="check ordinary reads while Elasticsearch and Redis are stopped")
    args = parser.parse_args()

    def request(path, expected=200, method="GET", data=None):
        req = Request(args.base_url + path, method=method,
                      data=json.dumps(data).encode() if data is not None else None,
                      headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=5) as result:
                status, body = result.status, result.read()
        except HTTPError as error:
            status, body = error.code, error.read()
        accepted=expected if isinstance(expected,tuple) else (expected,)
        if status not in accepted:
            raise RuntimeError(f"{method} {path}: expected {expected}, got {status}: {body!r}")
        if path == "/metrics":
            return body.decode()
        return json.loads(body)

    request("/healthz")
    request("/readyz")
    assert request("/v1/categories")["items"]
    if args.outage:
        request("/v1/products/1")
        request("/v1/categories/9/products")
        request("/v1/search?q=wireless",(503,504))
        print("Ordinary lookup and listing survived the cache and search outage")
        return

    key="SMOKE-"+uuid4().hex
    fields={"sku":key,"title":"Smoke verification lamp","description":"Steel desk lamp",
            "price":1499,"category_id":9,"brand_id":2,"attributes":{"color":"smoke-test","group":key},
            "images":[],"in_stock":True}
    first=request("/v1/products",201,"POST",fields)
    second=request("/v1/products",201,"POST",{**fields,"sku":key+"-2"})
    request("/v1/products",409,"POST",fields)
    path="/v1/products/"+str(first["id"])
    got=request(path+"?fresh=true")
    assert got["price"]==1499 and got["version"]==1
    assert request(path)["id"]==first["id"]
    request(path)
    patch={"version":1,"price":1299}
    got=request(path,200,"PATCH",patch)
    assert got["price"]==1299 and got["version"]==2
    request(path,409,"PATCH",patch)
    assert request(path+"?fresh=true")["version"]==2
    assert request(path)["version"]==2
    category="/v1/categories/9/products?limit=1&in_stock=true"
    page=request(category)
    if page.get("next_cursor"):
        next_page=request(category+"&cursor="+page["next_cursor"])
        assert page["items"][0]["id"]!=next_page["items"][0]["id"]
    if args.search:
        query={"q":"verification lamp","attr.color":"smoke-test","attr.group":key,"limit":"1"}
        search="/v1/search?"+urlencode(query)
        for _ in range(50):
            page=request(search)
            if page.get("next_cursor") and page["items"][0]["id"]==first["id"] and page["items"][0]["version"]==2:
                break
            time.sleep(0.3)
        else:
            raise RuntimeError("Elasticsearch did not expose the indexed version and cursor")
        next_page=request(search+"&cursor="+page["next_cursor"])
        assert next_page["items"][0]["id"]==second["id"]
        assert not next_page.get("next_cursor")
    metrics=request("/metrics")
    assert "catalog_http_requests_total" in metrics
    if args.search:
        assert 'catalog_cache_requests_total{outcome="hit"}' in metrics
    print("Catalog HTTP, validation, version conflict, cache visibility and cursor smoke passed")


if __name__=="__main__":
    main()
