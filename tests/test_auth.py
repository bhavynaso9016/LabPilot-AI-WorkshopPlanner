from tests.conftest import login


def test_first_registered_user_becomes_admin(client):
    r = client.post("/api/auth/register", json={"email": "First@Example.com", "full_name": "First", "password": "longenough"})
    assert r.status_code == 201
    assert r.json()["role"] == "admin" and r.json()["email"] == "first@example.com"
    r = client.post("/api/auth/register", json={"email": "second@example.com", "full_name": "Second", "password": "longenough"})
    assert r.json()["role"] == "member"


def test_register_validation_and_duplicates(client):
    assert client.post("/api/auth/register", json={"email": "bad", "full_name": "X Y", "password": "longenough"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "a@example.com", "full_name": "A B", "password": "short"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "a@example.com", "full_name": "A B", "password": "longenough"}).status_code == 201
    assert client.post("/api/auth/register", json={"email": "A@example.com", "full_name": "A B", "password": "longenough"}).status_code == 409


def test_login_and_me(client, seeded):
    headers = login(client, "anna@lab.test")
    r = client.get("/api/auth/me", headers=headers)
    assert r.status_code == 200 and r.json()["full_name"] == "Anna Schmidt"


def test_wrong_password_and_bad_token(client, seeded):
    assert client.post("/api/auth/token", data={"username": "anna@lab.test", "password": "nope-nope"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get("/api/auth/me").status_code == 401


def test_role_based_access(client, seeded):
    member = login(client, "anna@lab.test")
    admin = login(client, "admin@lab.test")
    body = {"name": "New Room", "capacity": 6}
    assert client.post("/api/rooms", json=body, headers=member).status_code == 403
    assert client.post("/api/rooms", json=body, headers=admin).status_code == 201
    assert client.get("/api/integrations", headers=member).status_code == 403


def test_admin_manages_roles_and_deactivation(client, seeded):
    admin = login(client, "admin@lab.test")
    r = client.patch(f"/api/users/{seeded['anna']}", json={"role": "organizer"}, headers=admin)
    assert r.status_code == 200 and r.json()["role"] == "organizer"
    client.patch(f"/api/users/{seeded['jonas']}", json={"is_active": False}, headers=admin)
    r = client.post("/api/auth/token", data={"username": "jonas@lab.test", "password": "password123"})
    assert r.status_code == 403
    # admins cannot lock themselves out
    assert client.patch(f"/api/users/{seeded['admin']}", json={"is_active": False}, headers=admin).status_code == 400
