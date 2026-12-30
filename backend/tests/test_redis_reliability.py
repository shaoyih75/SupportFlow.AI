"""Lesson 8: cache, rate limit, idempotency and health, against real Redis and PostgreSQL.

"Redis is down" uses a real client pointed at a port nobody listens on, so the actual
connection errors and timeouts are exercised, not a mock of them."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text

from app.api import health
from app.cache.rate_limit import RateLimiter
from app.cache.redis_client import create_redis
from app.db.base import utcnow
from app.deps import get_redis
from app.errors import RateLimitedError
from app.main import app
from app.models import Document, Ticket, TicketIdempotencyKey
from app.seed import ACME_WS_ID, ALICE_ID, BOB_ID, BOB_WS_ID

ACME = f"/api/workspaces/{ACME_WS_ID}"
TICKET = {"subject": "Refund", "priority": "HIGH"}


@pytest.fixture
def redis():
    return get_redis()


@pytest.fixture
def redis_down():
    app.dependency_overrides[get_redis] = lambda: create_redis("redis://127.0.0.1:1/0")
    yield
    del app.dependency_overrides[get_redis]


@pytest.fixture
def document(session):
    doc = Document(
        workspace_id=ACME_WS_ID, filename="refund-policy.txt", storage_key=f"test/{uuid4()}", content_type="text/plain",
        size_bytes=5, status="UPLOADED", upload_expires_at=utcnow(), uploaded_at=utcnow(),
    )
    session.add(doc)
    session.commit()
    return doc


def rename_behind_the_cache(session, document, filename):
    session.execute(text("UPDATE documents SET filename = :f WHERE id = :id"), {"f": filename, "id": document.id})
    session.commit()


def ticket_count(session, subject="Refund"):
    return session.scalar(select(func.count()).select_from(Ticket).where(Ticket.subject == subject))


# ---------- cache ----------

def test_document_is_read_from_postgres_once_then_from_redis(client, alice, document, redis):
    responses = [client.get(f"{ACME}/documents/{document.id}", headers=alice) for _ in range(5)]
    assert [r.headers["X-Cache"] for r in responses] == ["MISS", "HIT", "HIT", "HIT", "HIT"]
    assert all(r.json() == responses[0].json() for r in responses)
    assert 0 < redis.ttl(f"sf:{ACME_WS_ID}:doc:{document.id}") <= 30


def test_stale_value_lives_until_the_key_expires(client, alice, document, session, redis):
    url = f"{ACME}/documents/{document.id}"
    client.get(url, headers=alice)
    rename_behind_the_cache(session, document, "v2.txt")  # bypasses the API, so nothing invalidates
    assert client.get(url, headers=alice).json()["filename"] == "refund-policy.txt"

    redis.pexpire(f"sf:{ACME_WS_ID}:doc:{document.id}", 1)  # let the TTL run out now
    while redis.exists(f"sf:{ACME_WS_ID}:doc:{document.id}"):
        pass
    fresh = client.get(url, headers=alice)
    assert (fresh.headers["X-Cache"], fresh.json()["filename"]) == ("MISS", "v2.txt")


def test_completing_an_upload_invalidates_the_cached_document(client, alice):
    import httpx

    init = client.post(
        f"{ACME}/documents/upload-init", headers=alice,
        json={"filename": "a.txt", "content_type": "text/plain", "size_bytes": 5},
    ).json()
    url = f"{ACME}/documents/{init['document']['id']}"
    client.get(url, headers=alice)
    assert client.get(url, headers=alice).headers["X-Cache"] == "HIT"

    upload = init["upload"]
    httpx.post(upload["url"], data=upload["fields"], files={"file": ("a.txt", b"hello", "text/plain")}).raise_for_status()
    assert client.post(f"{url}/upload-complete", headers=alice).status_code == 200

    after = client.get(url, headers=alice)
    assert (after.headers["X-Cache"], after.json()["status"]) == ("MISS", "UPLOADED")


def test_marking_an_upload_expired_invalidates_the_cached_document(client, alice, session):
    init = client.post(
        f"{ACME}/documents/upload-init", headers=alice,
        json={"filename": "a.txt", "content_type": "text/plain", "size_bytes": 5},
    ).json()
    url = f"{ACME}/documents/{init['document']['id']}"
    assert client.get(url, headers=alice).json()["status"] == "PENDING"
    session.execute(text("UPDATE documents SET upload_expires_at = now() - interval '1 day'"))
    session.commit()
    assert client.post(f"{url}/upload-complete", headers=alice).status_code == 409
    assert client.get(url, headers=alice).json()["status"] == "EXPIRED"


def test_cached_data_is_still_behind_the_permission_check(client, alice, bob, document):
    url = f"{ACME}/documents/{document.id}"
    client.get(url, headers=alice)
    assert client.get(url, headers=bob).headers["X-Cache"] == "HIT"

    client.delete(f"{ACME}/members/{BOB_ID}", headers=alice)
    assert client.get(url, headers=bob).status_code == 403  # immediately, although the entry is still cached
    # and the same document id under another workspace does not hit Acme's entry
    assert client.get(f"/api/workspaces/{BOB_WS_ID}/documents/{document.id}", headers=bob).status_code == 404


def test_workspace_cache_is_shared_but_role_is_not(client, alice, carol):
    first = client.get(ACME, headers=alice)
    second = client.get(ACME, headers=carol)
    assert (first.headers["X-Cache"], first.json()["role"]) == ("MISS", "OWNER")
    assert (second.headers["X-Cache"], second.json()["role"]) == ("HIT", "VIEWER")


def test_member_changes_invalidate_the_workspace(client, alice):
    assert client.get(ACME, headers=alice).json()["member_count"] == 3
    client.delete(f"{ACME}/members/{BOB_ID}", headers=alice)
    assert client.get(ACME, headers=alice).json()["member_count"] == 2
    client.post(f"{ACME}/members", json={"email": "bob@example.com"}, headers=alice)
    assert client.get(ACME, headers=alice).json()["member_count"] == 3


def test_unreadable_cache_entry_is_replaced(client, alice, document, redis):
    redis.set(f"sf:{ACME_WS_ID}:doc:{document.id}", '{"old": "format"}')
    url = f"{ACME}/documents/{document.id}"
    assert [client.get(url, headers=alice).headers["X-Cache"] for _ in range(2)] == ["MISS", "HIT"]


# ---------- rate limit ----------

def ask(client, headers, workspace=ACME, question="What is the refund policy?"):
    return client.post(f"{workspace}/ai/answers", json={"question": question}, headers=headers)


def test_fourth_answer_is_rejected_and_the_window_ends(client, alice, redis):
    responses = [ask(client, alice) for _ in range(4)]
    assert [r.status_code for r in responses] == [200, 200, 200, 429]
    assert responses[3].json()["error"]["code"] == "RATE_LIMITED"
    assert 1 <= int(responses[3].headers["Retry-After"]) <= 10

    key = f"sf:{ACME_WS_ID}:limit:{ALICE_ID}:answer"
    redis.pexpire(key, 1)
    while redis.exists(key):
        pass
    assert ask(client, alice).status_code == 200


def test_later_requests_do_not_extend_the_window(redis):
    limiter = RateLimiter(redis, limit=1, window_seconds=10)
    limiter.check("sf:test:limit")
    redis.expire("sf:test:limit", 5)  # as if 5 seconds had passed
    with pytest.raises(RateLimitedError):
        limiter.check("sf:test:limit")
    assert redis.ttl("sf:test:limit") <= 5


def test_two_api_instances_share_one_quota():
    instances = [RateLimiter(create_redis(), limit=3, window_seconds=10) for _ in range(2)]

    def attempt(i):
        try:
            instances[i % 2].check("sf:test:shared")
            return True
        except RateLimitedError:
            return False

    with ThreadPoolExecutor(12) as pool:
        assert sum(pool.map(attempt, range(12))) == 3


def test_quota_is_per_user_and_workspace_and_only_counts_valid_requests(client, alice, bob, redis):
    assert ask(client, alice, question="").status_code == 422
    assert ask(client, alice, workspace=f"/api/workspaces/{BOB_WS_ID}").status_code == 403
    assert redis.keys("sf:*:limit:*") == []

    for _ in range(4):
        ask(client, alice)
    assert ask(client, bob).status_code == 200
    assert ask(client, bob, workspace=f"/api/workspaces/{BOB_WS_ID}").status_code == 200


def test_answer_cites_matching_documents(client, carol, document):
    citations = ask(client, carol).json()["citations"]
    assert citations == [{"document_id": str(document.id), "filename": "refund-policy.txt"}]


# ---------- idempotency ----------

def create(client, headers, key, body=TICKET):
    return client.post(f"{ACME}/tickets", json=body, headers={**headers, "Idempotency-Key": key})


def test_retry_returns_the_original_ticket(client, alice, session):
    first = create(client, alice, "refund-82")
    retry = create(client, alice, "refund-82", {"subject": "Refund ", "priority": "HIGH"})
    assert (first.status_code, retry.status_code) == (201, 200)
    assert retry.json() == first.json()
    assert client.get(f"{ACME}/tickets/{first.json()['id']}", headers=alice).json() == first.json()

    other = create(client, alice, "refund-82", {"subject": "Exchange", "priority": "HIGH"})
    assert (other.status_code, other.json()["error"]["code"]) == (409, "IDEMPOTENCY_KEY_REUSED")

    new = create(client, alice, "refund-83")
    assert new.status_code == 201 and new.json()["id"] != first.json()["id"]
    assert ticket_count(session) == 2


def test_eight_concurrent_requests_create_one_ticket(client, alice, session):
    with ThreadPoolExecutor(8) as pool:
        responses = list(pool.map(lambda _: create(client, alice, "same-key"), range(8)))
    assert sorted(r.status_code for r in responses) == [200] * 7 + [201]
    assert len({r.json()["id"] for r in responses}) == 1
    assert ticket_count(session) == 1


def test_retry_works_after_the_ticket_was_edited_or_deleted(client, alice, session):
    first = create(client, alice, "k").json()
    client.patch(f"{ACME}/tickets/{first['id']}", json={"subject": "Edited"}, headers=alice)
    assert create(client, alice, "k").json() == first
    client.delete(f"{ACME}/tickets/{first['id']}", headers=alice)
    assert create(client, alice, "k").json() == first
    assert ticket_count(session) == 0  # the retry did not bring it back


def test_keys_are_scoped_per_user_and_optional(client, alice, bob):
    assert create(client, alice, "k").status_code == 201
    assert create(client, bob, "k").status_code == 201
    for _ in range(2):
        assert client.post(f"{ACME}/tickets", json=TICKET, headers=alice).status_code == 201
    assert create(client, alice, "x" * 101).status_code == 422


def test_failed_creation_does_not_use_up_the_key(client, alice, session, monkeypatch):
    from app.repositories.postgres import PostgresTicketRepository

    def fail(self, ticket):
        raise RuntimeError("simulated crash after the key was claimed")

    with monkeypatch.context() as m:
        m.setattr(PostgresTicketRepository, "add", fail)
        with pytest.raises(RuntimeError):
            create(client, alice, "k")
    assert session.scalar(select(func.count()).select_from(TicketIdempotencyKey)) == 0
    assert create(client, alice, "k").status_code == 201


# ---------- Redis down ----------

def test_without_redis_reads_and_tickets_work_but_answers_stop(client, alice, document, session, redis_down):
    got = client.get(f"{ACME}/documents/{document.id}", headers=alice)
    assert (got.status_code, got.headers["X-Cache"]) == (200, "BYPASS")
    assert client.get(ACME, headers=alice).headers["X-Cache"] == "BYPASS"

    answer = ask(client, alice)
    assert (answer.status_code, answer.json()["error"]["code"]) == (503, "RATE_LIMIT_UNAVAILABLE")

    with ThreadPoolExecutor(8) as pool:
        statuses = sorted(r.status_code for r in pool.map(lambda _: create(client, alice, "k"), range(8)))
    assert statuses == [200] * 7 + [201]
    assert ticket_count(session) == 1

    # writes that invalidate must not fail either
    assert client.delete(f"{ACME}/members/{BOB_ID}", headers=alice).status_code == 204


# ---------- health ----------

def test_ready(client):
    assert client.get("/health/live").json() == {"status": "alive"}
    response = client.get("/health/ready")
    assert (response.status_code, response.json()) == (200, {"status": "ready", "database": "up", "redis": "up"})


def test_redis_down_is_degraded_but_still_ready(client, redis_down):
    assert client.get("/health/live").status_code == 200
    response = client.get("/health/ready")
    assert (response.status_code, response.json()) == (200, {"status": "degraded", "database": "up", "redis": "down"})


def test_database_down_is_unavailable_and_leaks_nothing(client, monkeypatch):
    monkeypatch.setattr(health, "engine", create_engine("postgresql+psycopg://secret:secret@127.0.0.1:1/x"))
    assert client.get("/health/live").status_code == 200
    response = client.get("/health/ready")
    assert (response.status_code, response.json()) == (503, {"status": "unavailable", "database": "down", "redis": "up"})
