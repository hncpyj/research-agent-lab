"""
Sign in with Google (memory/oauth.py, memory/google_oauth.py).

The whole security of the feature is in which identity is allowed to reach
which account, so that is what these cover: the provider must vouch for the
email, an existing account is linked only by a verified address, and an
account made this way has no password door.
"""
import base64
import json
import time

import pytest

import config
from memory import accounts, google_oauth, oauth
from memory.accounts import AccountError, create_user, verify_password


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "research.db"
    monkeypatch.setattr(config, "SQLITE_PATH", path)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return path


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://lab.example")


def _id_token(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{body}.signature"


def _claims(**over):
    base = {"sub": "google-subject-1", "email": "person@example.com", "email_verified": True,
            "aud": "client-123.apps.googleusercontent.com",
            "iss": "https://accounts.google.com", "exp": int(time.time()) + 600,
            "name": "A Person"}
    base.update(over)
    return base


# --- which identity reaches which account ------------------------------------

def test_a_new_google_identity_creates_a_verified_account(db):
    user = oauth.sign_in(oauth.GOOGLE, "sub-1", "New@Example.com", True, db_path=db)
    assert user.email == "new@example.com"
    assert user.email_verified
    linked = oauth.identities_of(user.user_id, db_path=db)
    assert [(i["provider"], i["email"]) for i in linked] == [("google", "new@example.com")]


def test_signing_in_again_returns_the_same_account(db):
    first = oauth.sign_in(oauth.GOOGLE, "sub-1", "person@example.com", True, db_path=db)
    again = oauth.sign_in(oauth.GOOGLE, "sub-1", "person@example.com", True, db_path=db)
    assert first.user_id == again.user_id
    assert accounts.count_users(db) == 1


def test_an_unverified_google_address_cannot_reach_any_account(db):
    """The takeover case: an address the provider will not vouch for proves
    nothing about who controls it."""
    create_user("person@example.com", "Str0ng!Passw0rd", db_path=db)
    with pytest.raises(AccountError):
        oauth.sign_in(oauth.GOOGLE, "sub-1", "person@example.com", False, db_path=db)
    assert oauth.identities_of(
        accounts.get_user_by_email("person@example.com", db).user_id, db_path=db) == []


def test_a_verified_address_links_the_existing_password_account(db):
    existing = create_user("person@example.com", "Str0ng!Passw0rd", db_path=db)
<<<<<<< HEAD
=======
    with pytest.raises(AccountError, match="Verify your existing"):
        oauth.sign_in(oauth.GOOGLE, "sub-1", "person@example.com", True, db_path=db)
    accounts.verify_email_token(accounts.issue_account_token(existing.user_id, "verify_email", db), db)
>>>>>>> develop
    linked = oauth.sign_in(oauth.GOOGLE, "sub-1", "person@example.com", True, db_path=db)
    assert linked.user_id == existing.user_id
    assert accounts.count_users(db) == 1
    # and the password still works: linking adds a door, it does not replace one
    assert verify_password("person@example.com", "Str0ng!Passw0rd", db_path=db) is not None


def test_a_different_address_does_not_reach_someone_elses_account(db):
    create_user("person@example.com", "Str0ng!Passw0rd", db_path=db)
    other = oauth.sign_in(oauth.GOOGLE, "sub-2", "someone@example.com", True, db_path=db)
    assert other.email == "someone@example.com"
    assert accounts.count_users(db) == 2


def test_an_account_made_through_google_has_no_password_door(db):
    """password_hash is stored empty, which no password can match."""
    user = oauth.sign_in(oauth.GOOGLE, "sub-1", "person@example.com", True, db_path=db)
    assert oauth.has_password(user.user_id, db_path=db) is False
    assert verify_password("person@example.com", "", db_path=db) is None
    assert verify_password("person@example.com", "Str0ng!Passw0rd", db_path=db) is None


def test_the_first_google_account_is_the_owner(db):
    user = oauth.sign_in(oauth.GOOGLE, "sub-1", "person@example.com", True, db_path=db)
    assert user.role == "owner"
    second = oauth.sign_in(oauth.GOOGLE, "sub-2", "other@example.com", True, db_path=db)
    assert second.role == "member"


def test_a_provider_that_returns_no_account_id_is_refused(db):
    with pytest.raises(AccountError):
        oauth.sign_in(oauth.GOOGLE, "", "person@example.com", True, db_path=db)


def test_an_address_that_is_not_an_address_is_refused(db):
    with pytest.raises(AccountError):
        oauth.sign_in(oauth.GOOGLE, "sub-1", "not-an-email", True, db_path=db)


# --- the flow ----------------------------------------------------------------

def test_without_credentials_the_flow_refuses_to_start(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "")
    assert config.google_oauth_configured() is False
    with pytest.raises(google_oauth.GoogleAuthError):
        google_oauth.start()


def test_the_authorization_url_carries_pkce_and_this_servers_redirect(configured):
    url, cookie = google_oauth.start()
    assert url.startswith(google_oauth.AUTH_ENDPOINT)
    assert "code_challenge_method=S256" in url
    assert "redirect_uri=https%3A%2F%2Flab.example%2Fapi%2Fauth%2Fgoogle%2Fcallback" in url
    kept = google_oauth._read_cookie(cookie)
    assert f"state={kept['state']}" in url
    assert kept["verifier"] not in url      # the verifier never leaves this server


def test_a_callback_this_server_did_not_start_is_refused(configured):
    _, cookie = google_oauth.start()
    with pytest.raises(google_oauth.GoogleAuthError):
        google_oauth.finish("code", "a-state-we-never-issued", cookie)
    with pytest.raises(google_oauth.GoogleAuthError):
        google_oauth.finish("code", "any-state", None)


def test_a_sign_in_left_too_long_is_refused(configured, monkeypatch):
    _, cookie = google_oauth.start()
    state = google_oauth._read_cookie(cookie)["state"]
    later = time.time() + google_oauth.STATE_TTL_S + 1
    monkeypatch.setattr(google_oauth.time, "time", lambda: later)
    with pytest.raises(google_oauth.GoogleAuthError, match="too long"):
        google_oauth.finish("code", state, cookie)


def _finish_with(configured_cookie, monkeypatch, claims, tokens=None):
    state = google_oauth._read_cookie(configured_cookie)["state"]
    monkeypatch.setattr(google_oauth, "_post",
                        lambda url, fields: tokens or {"id_token": _id_token(claims)})
    return google_oauth.finish("the-code", state, configured_cookie)


def test_a_good_callback_yields_the_verified_identity(configured, monkeypatch):
    _, cookie = google_oauth.start()
    identity = _finish_with(cookie, monkeypatch, _claims())
    assert identity == {"subject": "google-subject-1", "email": "person@example.com",
                        "email_verified": True, "name": "A Person"}


def test_a_token_minted_for_another_application_is_refused(configured, monkeypatch):
    """Without this check an ID token from any other Google client would do."""
    _, cookie = google_oauth.start()
    with pytest.raises(google_oauth.GoogleAuthError, match="different application"):
        _finish_with(cookie, monkeypatch, _claims(aud="someone-elses-client"))


def test_a_token_from_another_issuer_is_refused(configured, monkeypatch):
    _, cookie = google_oauth.start()
    with pytest.raises(google_oauth.GoogleAuthError, match="did not come from Google"):
        _finish_with(cookie, monkeypatch, _claims(iss="https://evil.example"))


def test_an_expired_token_is_refused(configured, monkeypatch):
    _, cookie = google_oauth.start()
    with pytest.raises(google_oauth.GoogleAuthError, match="expired"):
        _finish_with(cookie, monkeypatch, _claims(exp=int(time.time()) - 10))


def test_a_response_with_no_identity_is_refused(configured, monkeypatch):
    _, cookie = google_oauth.start()
    with pytest.raises(google_oauth.GoogleAuthError):
        _finish_with(cookie, monkeypatch, _claims(), tokens={"access_token": "a"})


@pytest.mark.parametrize("claims", [[], None, {"aud": "client-123.apps.googleusercontent.com", "iss": []}])
def test_malformed_provider_response_is_a_sign_in_error(configured, monkeypatch, claims):
    _, cookie = google_oauth.start()
    with pytest.raises(google_oauth.GoogleAuthError):
        _finish_with(cookie, monkeypatch, claims)


def test_an_unverified_claim_is_carried_through_as_unverified(configured, monkeypatch):
    """google_oauth reports what Google said; oauth.sign_in is what refuses it."""
    _, cookie = google_oauth.start()
    identity = _finish_with(cookie, monkeypatch, _claims(email_verified=False))
    assert identity["email_verified"] is False
<<<<<<< HEAD
=======


def test_google_browser_session(db, configured, monkeypatch):
    from fastapi.testclient import TestClient
    from ui.app import app
    from urllib.parse import parse_qs, urlsplit

    monkeypatch.setattr(config, "UI_TOKEN", "")
    client = TestClient(app, base_url="https://lab.example", follow_redirects=False)
    assert client.get("/api/auth/me").json()["google_sign_in"]
    start = client.get("/api/auth/google/start")
    assert start.status_code == 303
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    monkeypatch.setattr(google_oauth, "_post", lambda *args: {"id_token": _id_token(_claims())})
    callback = client.get("/api/auth/google/callback", params={"state": state, "code": "test"})
    assert callback.headers["location"] == "/app"
    assert client.get("/api/auth/me").json()["user"]["email"] == "person@example.com"
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").json()["user"] is None
    assert client.get("/api/auth/google/callback?error=access_denied").headers["location"] == "/login?google=cancelled"
    monkeypatch.setattr(config, "ALLOW_SIGNUP", False)
    with pytest.raises(AccountError, match="not accepting"):
        oauth.sign_in("google", "other", "other@example.com", True, db, allow_signup=False)
>>>>>>> develop
