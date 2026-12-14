import httpx
import pytest
import respx

from ccf.ingest.http import SourceClient, SourceError
from ccf.ingest.sources import RadarDeTrenes, extract_items

BASE = "https://radardetrenes.test/api/v1"


def client(**kw):
    waits = []
    c = SourceClient("radar", BASE, sleep=waits.append, **kw)
    return c, waits


@respx.mock
def test_retry_after_on_429():
    route = respx.get(f"{BASE}/fleet").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "7"}, json={"code": "rate_limited"}),
        httpx.Response(200, json={"trains": [{"id": "ld-1"}], "count": 1}),
    ])
    c, waits = client()
    res = c.get_json("/fleet", params={"type": "ld"})
    assert res.data["count"] == 1
    assert waits == [7.0]  # respeta la cabecera Retry-After
    assert route.call_count == 2


@respx.mock
def test_etag_not_modified_uses_cache():
    respx.get(f"{BASE}/fleet").mock(side_effect=[
        httpx.Response(200, headers={"ETag": '"v1"'}, json={"trains": [], "count": 0}),
        httpx.Response(304),
    ])
    c, _ = client()
    first = c.get_json("/fleet")
    second = c.get_json("/fleet")
    assert second.not_modified and second.data == first.data
    assert respx.calls[-1].request.headers["If-None-Match"] == '"v1"'


@respx.mock
def test_4xx_is_not_retried():
    respx.get(f"{BASE}/trains/x").mock(return_value=httpx.Response(
        404, json={"title": "Not found", "detail": "train x", "hint": "use /fleet ids"}))
    c, waits = client()
    with pytest.raises(SourceError, match="use /fleet ids"):
        c.get_json("/trains/x")
    assert waits == []


@respx.mock
def test_gives_up_after_retries():
    respx.get(f"{BASE}/fleet").mock(return_value=httpx.Response(503))
    c, waits = client(max_retries=2)
    with pytest.raises(SourceError):
        c.get_json("/fleet")
    assert len(waits) == 3


@respx.mock
def test_radar_fetch_fleet():
    respx.get(f"{BASE}/fleet").mock(return_value=httpx.Response(200, json={"trains": [{"id": "ld-1"}], "count": 1}))
    src = RadarDeTrenes(client=SourceClient("radar", BASE, sleep=lambda s: None))
    assert src.fetch_fleet("ld") == [{"id": "ld-1"}]


def test_extract_items_shapes():
    assert extract_items([{"a": 1}]) == [{"a": 1}]
    assert extract_items({"incidents": [{"a": 1}], "attribution": "x"}) == [{"a": 1}]
    assert extract_items({"whatever": [{"b": 2}]}) == [{"b": 2}]
    assert extract_items({"count": 0}) == []
