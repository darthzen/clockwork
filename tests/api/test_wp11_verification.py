"""AC-62: the OpenRouter provider client against an httpx.MockTransport.

The real client is only ever built with a mock transport (14.12 line 104),
so the real provider host appears in no test.
"""

import dataclasses
import httpx
import pytest

BASE = "https://openrouter.test/api/v1"
ENDPOINT = {"id": "ep-1", "name": "openrouter-main", "kind": "cloud",
            "provider_api": "openrouter"}
KEY_VAR = "CLOCKWORK_PROVIDER_KEY_OPENROUTER_MAIN"
KEY = "sk-test-123"


def provider():
    import clockwork.provider as p
    return p


def or_client(respond, base=BASE):
    calls = []

    def handler(request):
        calls.append(request)
        return respond(request)

    client = provider().OpenRouterClient(base, transport=httpx.MockTransport(handler))
    return client, calls


def data(**over):
    body = {
        "id": "gen-aaa",
        "model": "vendor/model-x",
        "total_cost": 0.0031,
        "native_tokens_prompt": 5125,
        "native_tokens_cached": 2000,
        "native_tokens_completion": 800,
        "provider_name": "x",
    }
    body.update(over)
    return {"data": body}


def ok(body):
    def respond(request):
        return httpx.Response(200, json=body)
    return respond


def status(code):
    def respond(request):
        return httpx.Response(code, json={"error": {"message": "no"}})
    return respond


def fetch_error(client, endpoint=ENDPOINT, generation_id="gen-aaa"):
    with pytest.raises(provider().ProviderError) as excinfo:
        client.fetch_generation(endpoint, generation_id)
    return excinfo.value


def test_ac_62_a_request_and_mapping(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(ok(data()))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert len(calls) == 1
    request = calls[0]
    assert request.method == "GET"
    assert str(request.url) == "https://openrouter.test/api/v1/generation?id=gen-aaa"
    assert request.headers["authorization"] == "Bearer sk-test-123"
    assert result == provider().GenerationRecord(
        model="vendor/model-x", cost_usd=0.0031, tokens_input=3125,
        tokens_output=800, tokens_cache_read=2000)
    assert request.extensions["timeout"]["read"] == 10


def test_ac_62_b_cached_tokens(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(ok(data(native_tokens_cached=None)))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.tokens_cache_read == 0
    assert result.tokens_input == 5125
    client, calls = or_client(ok(data(native_tokens_cached=6000)))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.tokens_input == 0
    assert result.tokens_cache_read == 6000


def test_ac_62_c_base_url_and_id(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(ok(data()), base="https://other.test/v9")
    client.fetch_generation(ENDPOINT, "gen/1 b&c")
    assert calls[0].url.host == "other.test"
    assert calls[0].url.path == "/v9/generation"
    assert calls[0].url.params["id"] == "gen/1 b&c"


def test_ac_62_d_retryable_statuses(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    for code in (404, 429, 500, 502, 503):
        client, calls = or_client(status(code))
        err = fetch_error(client)
        assert err.retryable is True
        assert str(err) == str(code)
        assert len(calls) == 1


def test_ac_62_e_permanent_statuses(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    for code in (401, 403, 400, 402):
        client, calls = or_client(status(code))
        err = fetch_error(client)
        assert err.retryable is False
        assert str(err) == str(code)
        assert len(calls) == 1


def test_ac_62_f_timeout_and_connection_error(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)

    def timeout_respond(request):
        raise httpx.ReadTimeout("timed out", request=request)

    def connect_respond(request):
        raise httpx.ConnectError("refused", request=request)

    client, calls = or_client(timeout_respond)
    err = fetch_error(client)
    assert err.retryable is True
    client, calls = or_client(connect_respond)
    err = fetch_error(client)
    assert err.retryable is True


def test_ac_62_g_no_key_no_request(store, monkeypatch):
    monkeypatch.delenv(KEY_VAR, raising=False)
    client, calls = or_client(ok(data()))
    err = fetch_error(client)
    assert str(err) == "provider key not configured"
    assert err.retryable is False
    assert calls == []
    monkeypatch.setenv(KEY_VAR, KEY)
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.model == "vendor/model-x"


def test_ac_62_h_key_belongs_to_the_endpoint(store, monkeypatch):
    monkeypatch.setenv("CLOCKWORK_PROVIDER_KEY_OPENROUTER_MAIN", "sk-main")
    monkeypatch.setenv("CLOCKWORK_PROVIDER_KEY_OR_EU_2", "sk-eu")
    endpoint_eu = {"id": "ep-2", "name": "or_eu-2", "kind": "cloud",
                   "provider_api": "openrouter"}
    client, calls = or_client(ok(data()))
    client.fetch_generation(ENDPOINT, "gen-aaa")
    client.fetch_generation(endpoint_eu, "gen-bbb")
    assert calls[0].headers["authorization"] == "Bearer sk-main"
    assert calls[1].headers["authorization"] == "Bearer sk-eu"


def test_ac_62_i_key_never_leaks(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(status(401))
    err = fetch_error(client)
    assert KEY not in str(err)
    assert KEY not in repr(err)
    client, calls = or_client(status(500))
    err = fetch_error(client)
    assert KEY not in str(err)
    assert KEY not in repr(err)

    def timeout_respond(request):
        raise httpx.ReadTimeout("timed out", request=request)

    client, calls = or_client(timeout_respond)
    err = fetch_error(client)
    assert KEY not in str(err)
    assert KEY not in repr(err)


def test_ac_62_j_200_that_is_not_a_record(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    bodies = [
        {},
        {"data": None},
        data(model=None),
        data(total_cost=None),
    ]
    for body in bodies:
        client, calls = or_client(ok(body))
        err = fetch_error(client)
        assert err.retryable is False
        assert str(err) == "invalid provider response"
        assert len(calls) == 1

    def html_respond(request):
        return httpx.Response(200, text="<html>")

    client, calls = or_client(html_respond)
    err = fetch_error(client)
    assert err.retryable is False
    assert str(err) == "invalid provider response"
    assert len(calls) == 1


def test_ac_62_k_missing_token_counts_are_zero(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(ok(data(native_tokens_prompt=None,
                                      native_tokens_cached=None)))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.tokens_input == 0
    body = data()
    del body["data"]["native_tokens_completion"]
    client, calls = or_client(ok(body))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.tokens_output == 0


def test_ac_62_l_fake_provider_client(store):
    p = provider()
    record = p.GenerationRecord(model="vendor/model-x", cost_usd=0.0031,
                                tokens_input=3125, tokens_output=800,
                                tokens_cache_read=2000)
    fake = p.FakeProviderClient({"g-ok": record,
                                 "g-bad": p.ProviderError("401", retryable=False)})
    assert fake.fetch_generation(ENDPOINT, "g-ok") == record
    err = fetch_error(fake, generation_id="g-bad")
    assert err.retryable is False
    assert str(err) == "401"
    err = fetch_error(fake, generation_id="g-missing")
    assert str(err) == "404"
    assert err.retryable is True


def test_ac_62_m_the_types(store):
    p = provider()
    names = [f.name for f in dataclasses.fields(p.GenerationRecord)]
    assert names == ["model", "cost_usd", "tokens_input", "tokens_output",
                     "tokens_cache_read"]
    err = p.ProviderError("x", True)
    assert isinstance(err, Exception)
    assert str(err) == "x"
    assert err.retryable is True
    assert p.ProviderError("y", False).retryable is False
