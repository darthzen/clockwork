"""Row-building helpers for the contract tests.

Every helper goes through ``tx.insert`` (the generic operation of 10.2) so
later packages can reuse them. NOT NULL columns and CHECK values come from
section 3 of the spec.
"""

from clockwork import ids


def make_user(tx, email=None, role="owner"):
    return tx.insert("users", {
        "id": ids.new_id(),
        "email": email or "alice@example.com",
        "display_name": "Alice",
        "password_hash": "argon2:whatever",
        "role": role,
    })


def make_project(tx, key="ALP"):
    return tx.insert("projects", {"id": ids.new_id(), "key": key, "name": key})


def make_endpoint(tx, name=None):
    return tx.insert("model_endpoints", {
        "id": ids.new_id(),
        "name": name or "local-gpu",
        "kind": "local",
        "per_gpu_hour_usd": 0.5,
    })


def make_agent(tx, endpoint, name=None, tier=2, role="worker", model="qwen3.8:27b"):
    return tx.insert("agents", {
        "id": ids.new_id(),
        "name": name or "worker-1",
        "role": role,
        "endpoint_id": endpoint["id"] if endpoint is not None else None,
        "model": model if endpoint is not None else None,
        "parameters_hash": "abc123",
        "tier": tier,
    })


def make_ticket(tx, project, number=1, title="Do the thing"):
    return tx.insert("tickets", {
        "id": ids.new_id(),
        "project_id": project["id"],
        "number": number,
        "title": title,
        "acceptance_criteria": "it works",
        "requires_verdict": False,
        "min_tier": 1,
        "max_attempts": 3,
    })


def make_run(tx, ticket, agent, endpoint, state="running"):
    return tx.insert("runs", {
        "id": ids.new_id(),
        "ticket_id": ticket["id"],
        "agent_id": agent["id"],
        "endpoint_id": endpoint["id"],
        "tier": agent["tier"],
        "state": state,
        "acceptance_criteria": ticket["acceptance_criteria"],
        "requires_verdict": ticket["requires_verdict"],
        "last_heartbeat_at": tx.now,
        "parameters_hash": "abc123",
        "started_at": tx.now,
    })
