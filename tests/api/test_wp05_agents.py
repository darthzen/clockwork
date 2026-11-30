"""WP-05: AC-19 to AC-22. Agents, endpoints and prices (14.6)."""

import json
from datetime import datetime, timedelta, timezone

from clockwork import clock
from clockwork.present import ts

FIXED = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

AGENT_KEYS = ["id", "name", "role", "endpoint_id", "model", "parameters",
              "parameters_hash", "tools", "tier", "is_active", "created_by",
              "created_at", "updated_by", "updated_at", "endpoint_name"]
ENDPOINT_KEYS = ["id", "name", "kind", "base_url", "provider_api",
                 "per_gpu_hour_usd", "gpu_count", "is_active", "created_by",
                 "created_at", "updated_by", "updated_at"]
PRICE_KEYS = ["id", "endpoint_id", "model", "input_per_mtok", "output_per_mtok",
              "cache_read_per_mtok", "created_by", "created_at", "updated_by",
              "updated_at"]

# The three test vectors of 3.14, lines 558 to 568 of spec/03-data-model.md,
# copied character for character.
VEC1_INPUT = '{"temperature": 0.8, "top_k": 40, "min_p": 0.05}'
VEC1_CANONICAL = '{"min_p":0.05,"temperature":0.8,"top_k":40}'
VEC1_HASH = "82a5dce1fef60147f31a02b68cc41bafe325eb5d31cccbca4ccbcdf80bb16674"
VEC2_INPUT = '{"top_k": 40.0, "min_p": 0.05, "temperature": 0.8, "top_p": null}'
VEC2_CANONICAL = '{"min_p":0.05,"temperature":0.8,"top_k":40}'
VEC2_HASH = "82a5dce1fef60147f31a02b68cc41bafe325eb5d31cccbca4ccbcdf80bb16674"
VEC3_INPUT = '{}'
VEC3_CANONICAL = '{}'
VEC3_HASH = "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"


def expect_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code
    return body


def named_fields(body):
    return [f["field"] for f in body["error"]["details"]["fields"]]


def no_secrets(response):
    assert "token_hash" not in response.text
    assert "password_hash" not in response.text


def assert_agent(obj):
    assert list(obj.keys()) == AGENT_KEYS
    return obj


def assert_endpoint(obj):
    assert list(obj.keys()) == ENDPOINT_KEYS
    return obj


def assert_price(obj):
    assert list(obj.keys()) == PRICE_KEYS
    return obj


def admin_body():
    """A body that would be valid for a global admin on POST /agents."""
    return {"name": "valid-agent", "role": "verifier"}


def endpoint_body(name, kind="local"):
    """A body that would be valid for a global admin on POST /endpoints."""
    if kind == "local":
        return {"name": name, "kind": "local", "per_gpu_hour_usd": 0.5}
    return {"name": name, "kind": "cloud", "provider_api": "openrouter"}


def price_body():
    """A body that would be valid for a global admin on PUT prices."""
    return {"model": "vendor/model-x", "input_per_mtok": 1.5, "output_per_mtok": 6}


def make_endpoint(client, headers, name, kind="local"):
    r = client.post("/api/v1/endpoints", headers=headers,
                    json=endpoint_body(name, kind))
    assert r.status_code == 201, r.text
    return assert_endpoint(r.json())


def make_agent(client, headers, name, **fields):
    body = {"name": name, "role": "verifier"}
    body.update(fields)
    r = client.post("/api/v1/agents", headers=headers, json=body)
    assert r.status_code == 201, r.text
    return assert_agent(r.json())


def list_agents(client, headers, **params):
    return client.get("/api/v1/agents", headers=headers, params=params)


def list_endpoints(client, headers, **params):
    return client.get("/api/v1/endpoints", headers=headers, params=params)


# --- AC-19: agents, parameters and the hash ---------------------------------


def test_ac_19_canonical_vectors(client):
    from clockwork import canonical

    for input_str, canonical_str, digest in (
            (VEC1_INPUT, VEC1_CANONICAL, VEC1_HASH),
            (VEC2_INPUT, VEC2_CANONICAL, VEC2_HASH),
            (VEC3_INPUT, VEC3_CANONICAL, VEC3_HASH)):
        data = json.loads(input_str)
        assert canonical.canonical_parameters(data) == canonical_str
        assert canonical.parameters_hash(data) == digest
    nested = '{"a":{"c":2},"l":[1,null],"t":true}'
    data = {"a": {"b": None, "c": 2.0}, "l": [1.0, None], "t": True}
    assert canonical.canonical_parameters(data) == nested


def test_ac_19_create_normalizes_parameters(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "gpu-a", "local")

    r = client.post("/api/v1/agents", headers=admin["headers"],
                    json={"name": "norm-agent", "role": "worker",
                          "endpoint_id": endpoint["id"],
                          "model": "qwen3.8:27b",
                          "parameters": json.loads(VEC2_INPUT)})
    assert r.status_code == 201
    agent = assert_agent(r.json())
    assert agent["parameters"] == json.loads(VEC2_CANONICAL)
    assert "top_p" not in agent["parameters"]
    assert type(agent["parameters"]["top_k"]) is int
    assert agent["parameters_hash"] == VEC2_HASH
    assert agent["role"] == "worker"
    assert agent["tools"] == []
    assert agent["tier"] == 2
    assert agent["is_active"] is True
    assert agent["endpoint_name"] == endpoint["name"]
    assert agent["created_by"] == admin["ref"]
    assert agent["created_at"] == ts(FIXED)
    assert agent["updated_by"] == admin["ref"]
    assert agent["updated_at"] == ts(FIXED)

    r = client.get("/api/v1/agents/{}".format(agent["id"]), headers=admin["headers"])
    assert r.status_code == 200
    assert r.json() == agent
    r = client.get("/api/v1/agents/norm-agent", headers=admin["headers"])
    assert r.status_code == 200
    assert r.json() == agent


def test_ac_19_hash_of_equal_parameters(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "gpu-b", "local")

    first = make_agent(client, admin["headers"], "hash-a", role="worker",
                       endpoint_id=endpoint["id"], model="m-1",
                       parameters=json.loads(VEC1_INPUT))
    second = make_agent(client, admin["headers"], "hash-b", role="worker",
                        endpoint_id=endpoint["id"], model="m-2",
                        parameters=json.loads(VEC1_INPUT))
    assert second["parameters_hash"] == first["parameters_hash"]

    bare = make_agent(client, admin["headers"], "hash-c", role="worker",
                      endpoint_id=endpoint["id"], model="m-3")
    assert bare["parameters"] == {}
    assert bare["parameters_hash"] == VEC3_HASH


def test_ac_19_duplicate_name(client, new_user):
    clock.set_for_tests(FIXED)
    admin1 = new_user(role="admin")
    admin2 = new_user(role="admin")
    endpoint = make_endpoint(client, admin1["headers"], "gpu-c", "local")
    first = make_agent(client, admin1["headers"], "dup-agent", role="worker",
                       endpoint_id=endpoint["id"], model="m-1")

    body = {"name": "dup-agent", "role": "worker",
            "endpoint_id": endpoint["id"], "model": "m-2"}
    r = client.post("/api/v1/agents", headers=admin2["headers"], json=body)
    b = expect_error(r, 409, "name_taken")
    assert b["error"]["details"] is None

    r = list_agents(client, admin1["headers"])
    assert r.status_code == 200
    dup_agent = "dup-agent"
    same_name = [a for a in r.json()["items"] if a["name"].startswith("dup")]
    assert len(same_name) == 1
    assert same_name[0]["model"] == "m-1"


def test_ac_19_patch_rules(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "gpu-d", "local")
    agent = make_agent(client, admin["headers"], "patch-a", role="worker",
                       endpoint_id=endpoint["id"], model="m-1")

    r = client.patch("/api/v1/agents/{}".format(agent["id"]),
                     headers=admin["headers"],
                     json={"parameters": json.loads(VEC2_INPUT)})
    assert r.status_code == 200
    patched = assert_agent(r.json())
    assert patched["parameters"] == json.loads(VEC2_CANONICAL)
    assert patched["parameters_hash"] == VEC2_HASH
    assert patched["updated_by"] == admin["ref"]

    r = client.patch("/api/v1/agents/patch-a", headers=admin["headers"],
                     json={"tier": 3, "tools": ["shell"], "is_active": False})
    assert r.status_code == 200
    patched = assert_agent(r.json())
    assert patched["tier"] == 3
    assert patched["tools"] == ["shell"]
    assert patched["is_active"] is False
    assert patched["parameters_hash"] == VEC2_HASH

    for field in ("parameters", "tools", "tier", "is_active"):
        body = {field: None}
        b = expect_error(client.patch(
            "/api/v1/agents/{}".format(agent["id"]),
            headers=admin["headers"], json=body), 422, "validation_failed")
        assert field in named_fields(b)


def test_ac_19_who(client, new_user, new_agent):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "gpu-e", "local")
    agent_row = make_agent(client, admin["headers"], "who-a", role="worker",
                           endpoint_id=endpoint["id"], model="m-1")
    member = new_user(role="member")
    viewer = new_user(role="viewer")
    none_user = new_user(role="none")
    agent_caller = new_agent()

    body = admin_body()
    for caller in (member, viewer, agent_caller):
        expect_error(client.post("/api/v1/agents", headers=caller["headers"],
                                 json=body), 403, "forbidden")
    expect_error(client.post("/api/v1/agents", json=body), 401, "unauthenticated")
    expect_error(client.patch("/api/v1/agents/{}".format(agent_row["id"]),
                              headers=member["headers"],
                              json={"tier": 1}), 403, "forbidden")
    expect_error(client.patch("/api/v1/agents/{}".format(agent_row["id"]),
                              headers=viewer["headers"],
                              json={"tier": 1}), 403, "forbidden")
    expect_error(client.patch("/api/v1/agents/{}".format(agent_row["id"]),
                              headers=agent_caller["headers"],
                              json={"tier": 1}), 403, "forbidden")
    expect_error(client.patch("/api/v1/agents/{}".format(agent_row["id"]),
                              json={"tier": 1}), 401, "unauthenticated")

    for caller in (member, none_user, agent_caller):
        r = list_agents(client, caller["headers"])
        assert r.status_code == 200
        r = client.get("/api/v1/agents/{}".format(agent_row["id"]),
                       headers=caller["headers"])
        assert r.status_code == 200
        assert r.json()["id"] == agent_row["id"]


def test_ac_19_validation(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "gpu-f", "local")
    valid = {"name": "val-a", "role": "worker", "endpoint_id": endpoint["id"],
             "model": "m-1"}

    def bad(extra):
        body = dict(valid)
        body.update(extra)
        b = expect_error(client.post("/api/v1/agents", headers=admin["headers"],
                                     json=body), 422, "validation_failed")
        return named_fields(b)

    for name in ("Bad", "-x", "", "a" * 101):
        assert "name" in bad({"name": name})
    body = dict(valid)
    del body["name"]
    assert "name" in named_fields(expect_error(
        client.post("/api/v1/agents", headers=admin["headers"], json=body),
        422, "validation_failed"))
    assert "role" in bad({"role": "boss"})
    assert "tier" in bad({"tier": 0})
    assert "tier" in bad({"tier": 5})
    assert "tools" in bad({"tools": ["t"] * 101})
    assert "parameters" in bad({"parameters": [1]})
    assert "parameters" in bad({"parameters": {"blob": "x" * 17000}})
    assert "colour" in bad({"colour": 1})


def test_ac_19_filters_and_paging(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "gpu-g", "local")
    worker = make_agent(client, admin["headers"], "filt-w", role="worker",
                        endpoint_id=endpoint["id"], model="m-1")
    verifier = make_agent(client, admin["headers"], "filt-v")
    runner = make_agent(client, admin["headers"], "filt-r", role="runner")
    r = client.patch("/api/v1/agents/{}".format(runner["id"]),
                     headers=admin["headers"], json={"is_active": False})
    assert r.status_code == 200

    r = list_agents(client, admin["headers"], role="verifier")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [a["id"] for a in items] == [verifier["id"]]
    r = list_agents(client, admin["headers"], is_active="false")
    assert r.status_code == 200
    assert [a["id"] for a in r.json()["items"]] == [runner["id"]]
    r = list_agents(client, admin["headers"], is_active="true")
    assert r.status_code == 200
    assert {a["id"] for a in r.json()["items"]} == {worker["id"], verifier["id"]}
    r = list_agents(client, admin["headers"])
    assert r.status_code == 200
    assert {a["id"] for a in r.json()["items"]} == \
        {worker["id"], verifier["id"], runner["id"]}

    r = list_agents(client, admin["headers"], limit=2)
    assert r.status_code == 200
    page1 = r.json()
    assert len(page1["items"]) == 2
    ids1 = [a["id"] for a in page1["items"]]
    assert ids1 == sorted(ids1, reverse=True)
    assert page1["next_cursor"] == ids1[-1]
    r = list_agents(client, admin["headers"], limit=2, cursor=page1["next_cursor"])
    assert r.status_code == 200
    page2 = r.json()
    assert len(page2["items"]) == 1
    assert page2["next_cursor"] is None
    assert len(ids1 + [a["id"] for a in page2["items"]]) == 3

    for params in ({"role": "boss"}, {"is_active": "maybe"},
                   {"limit": 0}, {"limit": 201}):
        expect_error(list_agents(client, admin["headers"], **params),
                     422, "validation_failed")
    expect_error(client.get("/api/v1/agents/" + "a" * 26,
                            headers=admin["headers"]), 404, "not_found")


# --- AC-20: the worker rule and the local-endpoint rule ---------------------


def test_ac_20_worker_requires_endpoint_and_model(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "gpu-h", "local")

    def bad(extra):
        body = {"name": "w-a", "role": "worker"}
        body.update(extra)
        b = expect_error(client.post("/api/v1/agents", headers=admin["headers"],
                                     json=body), 422, "validation_failed")
        return named_fields(b)

    assert "endpoint_id" in bad({"model": "m-1"})
    assert "model" in bad({"endpoint_id": endpoint["id"]})
    assert set(bad({})) == {"endpoint_id", "model"}
    body = {"name": "w-b", "role": "worker", "endpoint_id": None, "model": None}
    b = expect_error(client.post("/api/v1/agents", headers=admin["headers"],
                                 json=body), 422, "validation_failed")
    assert set(named_fields(b)) == {"endpoint_id", "model"}
    assert "endpoint_id" in bad({"endpoint_id": "a" * 26, "model": "m-1"})

    r = list_agents(client, admin["headers"])
    assert r.status_code == 200
    assert not [a for a in r.json()["items"] if a["name"].startswith("w-")]
    ok = make_agent(client, admin["headers"], "w-ok", role="worker",
                    endpoint_id=endpoint["id"], model="m-1")
    r = list_agents(client, admin["headers"])
    assert [a["id"] for a in r.json()["items"]] == [ok["id"]]


def test_ac_20_non_worker_without_endpoint(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    verifier = make_agent(client, admin["headers"], "nw-v")
    assert verifier["endpoint_id"] is None
    assert verifier["model"] is None
    assert verifier["endpoint_name"] is None
    runner = make_agent(client, admin["headers"], "nw-r", role="runner")
    assert runner["endpoint_id"] is None
    assert runner["model"] is None
    assert runner["endpoint_name"] is None


def test_ac_20_patch_null_rules(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "gpu-i", "local")
    worker = make_agent(client, admin["headers"], "pn-w", role="worker",
                        endpoint_id=endpoint["id"], model="m-1")

    b = expect_error(client.patch(
        "/api/v1/agents/{}".format(worker["id"]), headers=admin["headers"],
        json={"endpoint_id": None}), 422, "validation_failed")
    assert "endpoint_id" in named_fields(b)
    b = expect_error(client.patch(
        "/api/v1/agents/{}".format(worker["id"]), headers=admin["headers"],
        json={"model": None}), 422, "validation_failed")
    assert "model" in named_fields(b)
    r = client.get("/api/v1/agents/{}".format(worker["id"]),
                   headers=admin["headers"])
    assert r.status_code == 200
    assert r.json()["endpoint_id"] == endpoint["id"]
    assert r.json()["model"] == "m-1"

    verifier = make_agent(client, admin["headers"], "pn-v", role="verifier",
                          endpoint_id=endpoint["id"], model="m-2")
    r = client.patch("/api/v1/agents/{}".format(verifier["id"]),
                     headers=admin["headers"],
                     json={"endpoint_id": None, "model": None})
    assert r.status_code == 200
    patched = assert_agent(r.json())
    assert patched["endpoint_id"] is None
    assert patched["model"] is None


def test_ac_20_endpoint_kind_rules(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")

    b = expect_error(client.post(
        "/api/v1/endpoints", headers=admin["headers"],
        json={"name": "ep-a", "kind": "local"}), 422, "validation_failed")
    assert "per_gpu_hour_usd" in named_fields(b)
    b = expect_error(client.post(
        "/api/v1/endpoints", headers=admin["headers"],
        json={"name": "ep-b", "kind": "local", "per_gpu_hour_usd": 0.5,
              "provider_api": "openrouter"}), 422, "validation_failed")
    assert "provider_api" in named_fields(b)
    r = list_endpoints(client, admin["headers"])
    assert r.status_code == 200
    assert not [e for e in r.json()["items"] if e["name"].startswith("ep-")]

    local = make_endpoint(client, admin["headers"], "ep-local", "local")
    assert local["provider_api"] == "none"
    assert local["gpu_count"] == 1
    assert local["base_url"] is None
    assert local["is_active"] is True
    assert local["created_by"] == admin["ref"]
    assert local["created_at"] == ts(FIXED)
    r = list_endpoints(client, admin["headers"])
    assert [e["id"] for e in r.json()["items"]] == [local["id"]]

    cloud = make_endpoint(client, admin["headers"], "ep-cloud", "cloud")
    assert cloud["per_gpu_hour_usd"] is None


def test_ac_20_endpoint_patch_rules(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    local = make_endpoint(client, admin["headers"], "ep-p-local", "local")
    cloud = make_endpoint(client, admin["headers"], "ep-p-cloud", "cloud")

    b = expect_error(client.patch(
        "/api/v1/endpoints/{}".format(local["id"]), headers=admin["headers"],
        json={"per_gpu_hour_usd": None}), 422, "validation_failed")
    assert "per_gpu_hour_usd" in named_fields(b)
    b = expect_error(client.patch(
        "/api/v1/endpoints/{}".format(local["id"]), headers=admin["headers"],
        json={"provider_api": "openrouter"}), 422, "validation_failed")
    assert "provider_api" in named_fields(b)

    r = client.patch("/api/v1/endpoints/{}".format(cloud["id"]),
                     headers=admin["headers"], json={"per_gpu_hour_usd": None})
    assert r.status_code == 200
    assert r.json()["per_gpu_hour_usd"] is None

    r = client.patch("/api/v1/endpoints/{}".format(local["id"]),
                     headers=admin["headers"],
                     json={"base_url": "http://gpu:8000/v1", "gpu_count": 2,
                           "is_active": False})
    assert r.status_code == 200
    patched = assert_endpoint(r.json())
    assert patched["base_url"] == "http://gpu:8000/v1"
    assert patched["gpu_count"] == 2
    assert patched["is_active"] is False
    assert patched["updated_by"] == admin["ref"]

    for field in ("provider_api", "gpu_count", "is_active"):
        b = expect_error(client.patch(
            "/api/v1/endpoints/{}".format(local["id"]),
            headers=admin["headers"], json={field: None}),
            422, "validation_failed")
        assert field in named_fields(b)


def test_ac_20_endpoint_create_validation(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")

    def bad(body):
        return named_fields(expect_error(
            client.post("/api/v1/endpoints", headers=admin["headers"],
                        json=body), 422, "validation_failed"))

    assert "kind" in bad({"name": "ep-v", "kind": "edge"})
    assert "kind" in bad({"name": "ep-v", "per_gpu_hour_usd": 0.5})
    assert "per_gpu_hour_usd" in bad(
        {"name": "ep-v", "kind": "local", "per_gpu_hour_usd": -1})
    assert "gpu_count" in bad(
        {"name": "ep-v", "kind": "local", "per_gpu_hour_usd": 0.5,
         "gpu_count": 0})
    assert "name" in bad({"name": "Bad", "kind": "local",
                          "per_gpu_hour_usd": 0.5})

    first = make_endpoint(client, admin["headers"], "ep-dup", "local")
    b = expect_error(client.post(
        "/api/v1/endpoints", headers=admin["headers"],
        json={"name": "ep-dup", "kind": "local", "per_gpu_hour_usd": 0.5}),
        409, "name_taken")
    assert b["error"]["details"] is None
    r = list_endpoints(client, admin["headers"])
    assert [e["id"] for e in r.json()["items"]] == [first["id"]]


def test_ac_20_endpoint_who_and_paging(client, new_user, new_agent):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    e1 = make_endpoint(client, admin["headers"], "who-1", "local")
    e2 = make_endpoint(client, admin["headers"], "who-2", "local")
    e3 = make_endpoint(client, admin["headers"], "who-3", "local")
    member = new_user(role="member")

    body = endpoint_body("who-x", "local")
    expect_error(client.post("/api/v1/endpoints", headers=member["headers"],
                             json=body), 403, "forbidden")
    expect_error(client.post("/api/v1/endpoints", json=body), 401,
                 "unauthenticated")
    expect_error(client.patch("/api/v1/endpoints/{}".format(e1["id"]),
                              headers=member["headers"],
                              json={"gpu_count": 2}), 403, "forbidden")
    expect_error(client.patch("/api/v1/endpoints/{}".format(e1["id"]),
                              json={"gpu_count": 2}), 401, "unauthenticated")

    r = list_endpoints(client, member["headers"])
    assert r.status_code == 200
    assert len(r.json()["items"]) == 3
    r = client.get("/api/v1/endpoints/{}".format(e1["id"]),
                   headers=member["headers"])
    assert r.status_code == 200
    assert r.json()["id"] == e1["id"]
    r = client.get("/api/v1/endpoints/who-1", headers=member["headers"])
    assert r.status_code == 200
    assert r.json()["id"] == e1["id"]

    r = list_endpoints(client, admin["headers"], limit=2)
    assert r.status_code == 200
    page1 = r.json()
    assert len(page1["items"]) == 2
    ids1 = [e["id"] for e in page1["items"]]
    assert ids1 == sorted(ids1, reverse=True)
    assert page1["next_cursor"] == ids1[-1]
    r = list_endpoints(client, admin["headers"], limit=2,
                       cursor=page1["next_cursor"])
    assert r.status_code == 200
    page2 = r.json()
    assert len(page2["items"]) == 1
    assert page2["next_cursor"] is None
    assert len(ids1 + [e["id"] for e in page2["items"]]) == 3

    expect_error(client.get("/api/v1/endpoints/" + "a" * 26,
                            headers=admin["headers"]), 404, "not_found")

    agent_caller = new_agent()
    expect_error(client.post("/api/v1/endpoints",
                             headers=agent_caller["headers"],
                             json=body), 403, "forbidden")
    expect_error(client.patch("/api/v1/endpoints/{}".format(e1["id"]),
                              headers=agent_caller["headers"],
                              json={"gpu_count": 2}), 403, "forbidden")
    r = list_endpoints(client, agent_caller["headers"])
    assert r.status_code == 200
    agent_ids = [e["id"] for e in r.json()["items"]]
    assert e1["id"] in agent_ids
    assert e2["id"] in agent_ids
    assert e3["id"] in agent_ids
    r = client.get("/api/v1/endpoints/{}".format(e1["id"]),
                   headers=agent_caller["headers"])
    assert r.status_code == 200
    assert r.json()["id"] == e1["id"]
    r = client.get("/api/v1/endpoints/who-1", headers=agent_caller["headers"])
    assert r.status_code == 200
    assert r.json()["id"] == e1["id"]


def test_ac_20_provider_keys_never_leak(client, new_user, monkeypatch):
    clock.set_for_tests(FIXED)
    monkeypatch.setenv("CLOCKWORK_PROVIDER_KEY_OPENROUTER_MAIN",
                       "sk-sentinel-7f3a")
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "openrouter-main",
                             "cloud")
    secret = "sk-sentinel-7f3a"
    assert secret not in str(endpoint)

    r = client.get("/api/v1/endpoints/{}".format(endpoint["id"]),
                   headers=admin["headers"])
    assert r.status_code == 200
    assert secret not in r.text
    r = list_endpoints(client, admin["headers"])
    assert r.status_code == 200
    assert secret not in r.text

    r = client.patch("/api/v1/endpoints/{}".format(endpoint["id"]),
                     headers=admin["headers"], json={"gpu_count": 2})
    assert r.status_code == 200
    assert secret not in r.text

    r = client.get("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                   headers=admin["headers"])
    assert r.status_code == 200
    assert secret not in r.text

    body = endpoint_body("openrouter-main", "cloud")
    body["api_key"] = "sk-x"
    b = expect_error(client.post("/api/v1/endpoints", headers=admin["headers"],
                                 json=body), 422, "validation_failed")
    assert "api_key" in named_fields(b)


# --- AC-21: prices ------------------------------------------------------------


def test_ac_21_put_inserts(client, new_user):
    clock.set_for_tests(FIXED)
    a1 = new_user(role="admin")
    endpoint = make_endpoint(client, a1["headers"], "pr-e", "local")

    r = client.put("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                   headers=a1["headers"],
                   json={"model": "vendor/model-x", "input_per_mtok": 1.5,
                         "output_per_mtok": 6, "cache_read_per_mtok": 0.3})
    assert r.status_code == 200
    price = assert_price(r.json())
    assert price["model"] == "vendor/model-x"
    assert price["input_per_mtok"] == 1.5
    assert price["output_per_mtok"] == 6
    assert price["cache_read_per_mtok"] == 0.3
    assert price["endpoint_id"] == endpoint["id"]
    assert price["created_by"] == a1["ref"]
    assert price["created_at"] == ts(FIXED)

    r = client.get("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                   headers=a1["headers"])
    assert r.status_code == 200
    body = r.json()
    assert list(body.keys()) == ["items"]
    assert len(body["items"]) == 1
    assert body["items"][0] == price


def test_ac_21_second_put_replaces(client, new_user):
    clock.set_for_tests(FIXED)
    a1 = new_user(role="admin")
    a2 = new_user(role="admin")
    endpoint = make_endpoint(client, a1["headers"], "pr-r", "local")
    r = client.put("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                   headers=a1["headers"],
                   json={"model": "vendor/model-x", "input_per_mtok": 1.5,
                         "output_per_mtok": 6, "cache_read_per_mtok": 0.3})
    assert r.status_code == 200
    price = r.json()

    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = client.put("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                   headers=a2["headers"],
                   json={"model": "vendor/model-x", "input_per_mtok": 2,
                         "output_per_mtok": 8})
    assert r.status_code == 200
    replaced = assert_price(r.json())
    assert replaced["id"] == price["id"]
    assert replaced["input_per_mtok"] == 2
    assert replaced["output_per_mtok"] == 8
    assert replaced["cache_read_per_mtok"] == 0
    assert replaced["created_by"] == a1["ref"]
    assert replaced["created_at"] == price["created_at"]
    assert replaced["updated_by"] == a2["ref"]
    assert replaced["updated_at"] == ts(FIXED + timedelta(hours=1))

    r = client.get("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                   headers=a1["headers"])
    assert r.status_code == 200
    assert len(r.json()["items"]) == 1


def test_ac_21_ordering_and_name_path(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    e = make_endpoint(client, admin["headers"], "pr-o", "local")
    f = make_endpoint(client, admin["headers"], "pr-o-2", "local")

    r = client.put("/api/v1/endpoints/{}/prices".format(e["id"]),
                   headers=admin["headers"],
                   json={"model": "b-model", "input_per_mtok": 1,
                         "output_per_mtok": 1})
    assert r.status_code == 200
    r = client.put("/api/v1/endpoints/{}/prices".format(e["id"]),
                   headers=admin["headers"],
                   json={"model": "a-model", "input_per_mtok": 1,
                         "output_per_mtok": 1})
    assert r.status_code == 200
    r = client.put("/api/v1/endpoints/{}/prices".format(f["id"]),
                   headers=admin["headers"],
                   json={"model": "a-model", "input_per_mtok": 1,
                         "output_per_mtok": 1})
    assert r.status_code == 200

    r = client.get("/api/v1/endpoints/{}/prices".format(e["id"]),
                   headers=admin["headers"])
    assert r.status_code == 200
    items = r.json()["items"]
    assert [p["model"] for p in items] == ["a-model", "b-model"]
    r = client.get("/api/v1/endpoints/{}/prices".format(f["id"]),
                   headers=admin["headers"])
    assert [p["model"] for p in r.json()["items"]] == ["a-model"]

    r = client.get("/api/v1/endpoints/pr-o/prices", headers=admin["headers"])
    assert r.status_code == 200
    assert [p["model"] for p in r.json()["items"]] == ["a-model", "b-model"]
    r = client.put("/api/v1/endpoints/pr-o/prices", headers=admin["headers"],
                   json={"model": "a-model", "input_per_mtok": 2,
                         "output_per_mtok": 2})
    assert r.status_code == 200
    assert r.json()["input_per_mtok"] == 2


def test_ac_21_delete(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    e = make_endpoint(client, admin["headers"], "pr-d", "local")
    f = make_endpoint(client, admin["headers"], "pr-d-2", "local")
    r = client.put("/api/v1/endpoints/{}/prices".format(e["id"]),
                   headers=admin["headers"],
                   json={"model": "m-a", "input_per_mtok": 1,
                         "output_per_mtok": 1})
    assert r.status_code == 200
    price_a = r.json()
    r = client.put("/api/v1/endpoints/{}/prices".format(e["id"]),
                   headers=admin["headers"],
                   json={"model": "m-b", "input_per_mtok": 1,
                         "output_per_mtok": 1})
    assert r.status_code == 200
    price_b = r.json()

    r = client.delete("/api/v1/endpoints/{}/prices/{}".format(e["id"],
                                                              price_a["id"]),
                      headers=admin["headers"])
    assert r.status_code == 200
    assert r.json() == {"deleted": True}
    r = client.get("/api/v1/endpoints/{}/prices".format(e["id"]),
                   headers=admin["headers"])
    assert r.status_code == 200
    items = r.json()["items"]
    assert [p["id"] for p in items] == [price_b["id"]]

    expect_error(client.delete(
        "/api/v1/endpoints/{}/prices/{}".format(e["id"], price_a["id"]),
        headers=admin["headers"]), 404, "not_found")
    expect_error(client.delete(
        "/api/v1/endpoints/{}/prices/{}".format(f["id"], price_a["id"]),
        headers=admin["headers"]), 404, "not_found")
    r = client.get("/api/v1/endpoints/{}/prices".format(e["id"]),
                   headers=admin["headers"])
    assert [p["id"] for p in r.json()["items"]] == [price_b["id"]]

    expect_error(client.get(
        "/api/v1/endpoints/{}/prices".format("a" * 26),
        headers=admin["headers"]), 404, "not_found")
    expect_error(client.put(
        "/api/v1/endpoints/{}/prices".format("a" * 26),
        headers=admin["headers"], json=price_body()), 404, "not_found")


def test_ac_21_price_who_and_validation(client, new_user, new_agent):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "pr-w", "local")
    r = client.put("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                   headers=admin["headers"],
                   json={"model": "m-1", "input_per_mtok": 1,
                         "output_per_mtok": 1})
    assert r.status_code == 200
    price = r.json()
    member = new_user(role="member")
    agent_caller = new_agent()

    expect_error(client.put(
        "/api/v1/endpoints/{}/prices".format(endpoint["id"]),
        headers=member["headers"], json=price_body()), 403, "forbidden")
    expect_error(client.put(
        "/api/v1/endpoints/{}/prices".format(endpoint["id"]),
        headers=agent_caller["headers"], json=price_body()), 403,
        "forbidden")
    expect_error(client.delete(
        "/api/v1/endpoints/{}/prices/{}".format(endpoint["id"], price["id"]),
        headers=member["headers"]), 403, "forbidden")
    expect_error(client.delete(
        "/api/v1/endpoints/{}/prices/{}".format(endpoint["id"], price["id"]),
        headers=agent_caller["headers"]), 403, "forbidden")

    for caller in (member, agent_caller):
        r = client.get("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                       headers=caller["headers"])
        assert r.status_code == 200
        assert len(r.json()["items"]) == 1

    def bad(extra):
        body = dict(price_body())
        body.update(extra)
        b = expect_error(client.put(
            "/api/v1/endpoints/{}/prices".format(endpoint["id"]),
            headers=admin["headers"], json=body), 422,
            "validation_failed")
        return named_fields(b)

    assert "input_per_mtok" in bad({"input_per_mtok": -1})
    assert "model" in bad({"model": None})
    assert "output_per_mtok" in bad({"output_per_mtok": None})
    r = client.get("/api/v1/endpoints/{}/prices".format(endpoint["id"]),
                   headers=admin["headers"])
    assert [p["id"] for p in r.json()["items"]] == [price["id"]]


# --- AC-22: agent credentials, and fields that never change -------------------


def test_ac_22_worker_token(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "tok-ep", "local")
    agent = make_agent(client, admin["headers"], "tok-a", role="worker",
                       endpoint_id=endpoint["id"], model="m-1", tier=3)

    r = client.post("/api/v1/auth/tokens",
                    json={"name": "harness",
                          "principal": "agent:{}".format(agent["id"])},
                    headers=admin["headers"])
    assert r.status_code == 201
    no_secrets(r)
    token = r.json()["token"]

    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200
    no_secrets(r)
    body = r.json()
    assert body["principal"] == "agent:{}".format(agent["id"])
    assert body["user"] is None
    me = assert_agent(body["agent"])
    assert me["id"] == agent["id"]
    assert me["role"] == "worker"
    assert me["tier"] == 3
    assert me["endpoint_name"] == endpoint["name"]


def test_ac_22_verifier_token_and_inactivity(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    agent = make_agent(client, admin["headers"], "tok-v")

    r = client.post("/api/v1/auth/tokens",
                    json={"name": "harness",
                          "principal": "agent:{}".format(agent["id"])},
                    headers=admin["headers"])
    assert r.status_code == 201
    token = r.json()["token"]
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200
    me = r.json()["agent"]
    assert me["role"] == "verifier"
    assert me["endpoint_name"] is None

    r = client.patch("/api/v1/agents/{}".format(agent["id"]),
                     headers=admin["headers"], json={"is_active": False})
    assert r.status_code == 200
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200
    assert r.json()["agent"]["is_active"] is False
    expect_error(client.post("/api/v1/agents",
                             headers={"Authorization": "Bearer " + token},
                             json=admin_body()), 403, "forbidden")


def test_ac_22_agent_fields_never_change(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "nf-ep", "local")
    agent = make_agent(client, admin["headers"], "nf-a", role="worker",
                       endpoint_id=endpoint["id"], model="m-1")

    b = expect_error(client.patch(
        "/api/v1/agents/{}".format(agent["id"]), headers=admin["headers"],
        json={"name": "other"}), 422, "validation_failed")
    assert "name" in named_fields(b)
    b = expect_error(client.patch(
        "/api/v1/agents/{}".format(agent["id"]), headers=admin["headers"],
        json={"role": "runner"}), 422, "validation_failed")
    assert "role" in named_fields(b)
    r = client.get("/api/v1/agents/{}".format(agent["id"]),
                   headers=admin["headers"])
    assert r.status_code == 200
    assert r.json()["name"] == "nf-a"
    assert r.json()["role"] == "worker"


def test_ac_22_endpoint_fields_never_change(client, new_user):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    endpoint = make_endpoint(client, admin["headers"], "nf-ep-2", "local")

    b = expect_error(client.patch(
        "/api/v1/endpoints/{}".format(endpoint["id"]), headers=admin["headers"],
        json={"name": "other"}), 422, "validation_failed")
    assert "name" in named_fields(b)
    b = expect_error(client.patch(
        "/api/v1/endpoints/{}".format(endpoint["id"]), headers=admin["headers"],
        json={"kind": "cloud"}), 422, "validation_failed")
    assert "kind" in named_fields(b)
    r = client.get("/api/v1/endpoints/{}".format(endpoint["id"]),
                   headers=admin["headers"])
    assert r.status_code == 200
    assert r.json()["name"] == "nf-ep-2"
    assert r.json()["kind"] == "local"
