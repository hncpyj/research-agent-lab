"""
Sign in with an outside identity provider, currently Google.

An account here is still a row in `users`; what this module adds is a second
way to prove you are its owner. `user_identities` maps a provider's permanent
id for a person to that row.

Three rules decide how an identity is allowed to reach an account, and they
are the whole security of the feature:

- The provider must say the email is verified. An unverified address proves
  nothing about who controls it, so it cannot be used to reach an account.
- An existing account is linked only by that verified email. This is the
  takeover risk: someone who could register an unverified address at the
  provider must not thereby acquire the account of whoever owns it here.
- An account created this way has no password. `password_hash` is stored
  empty, which `_password_matches` cannot match, so the password door stays
  shut until the person sets one through the reset flow.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

from memory import accounts, database

logger = logging.getLogger(__name__)

GOOGLE = "google"


def _connect(db_path: Path | None = None) -> database.ConnectionAdapter:
    return database.prepare_connection(accounts._connect(db_path), _init_schema)


def _init_schema(conn: database.ConnectionAdapter) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_identities (
            provider   TEXT NOT NULL,
            subject    TEXT NOT NULL,
            user_id    TEXT NOT NULL,
            email      TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (provider, subject),
            FOREIGN KEY (user_id) REFERENCES users(user_id)
        )
        """
    )


def identities_of(user_id: str, db_path: Path | None = None) -> list[dict]:
    """Which providers this account can sign in with, for the security page."""
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT provider, email, created_at FROM user_identities WHERE user_id = ? "
            "ORDER BY created_at", (user_id,)).fetchall()
        return [{"provider": r["provider"], "email": r["email"], "linked_at": r["created_at"]}
                for r in rows]
    finally:
        conn.close()


def sign_in(provider: str, subject: str, email: str, email_verified: bool,
            db_path: Path | None = None, *, allow_signup: bool = True) -> accounts.User:
    """
    The account this provider identity belongs to, creating or linking it.

    Raises AccountError when the provider will not vouch for the address.
    """
    email = (email or "").strip().lower()
    if not subject:
        raise accounts.AccountError("The sign-in provider returned no account id.")
    if not email_verified or not accounts._EMAIL.match(email):
        raise accounts.AccountError(
            "Your Google account's email address is not verified, so it cannot be used to sign in.")

    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT user_id FROM user_identities WHERE provider = ? AND subject = ?",
            (provider, subject)).fetchone()
        if row is not None:
            user = accounts.get_user(row["user_id"], db_path)
            if user is None:                      # account removed under the identity
                conn.execute("DELETE FROM user_identities WHERE provider = ? AND subject = ?",
                             (provider, subject))
                conn.commit()
            else:
                conn.execute("UPDATE users SET last_login_at = ? WHERE user_id = ?",
                             (accounts._now(), user.user_id))
                conn.commit()
                return user

        existing = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if existing is not None:
            user_id = existing["user_id"]
            # The provider has verified this address, so the account is reachable
            # even if its own verification was never completed.
            conn.execute(
                "UPDATE users SET last_login_at = ?, "
                "email_verified_at = COALESCE(email_verified_at, ?) WHERE user_id = ?",
                (accounts._now(), accounts._now(), user_id))
        else:
            first = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            if not first and not allow_signup:
                raise accounts.AccountError("This server is not accepting new accounts.")
            user_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO users (user_id, email, password_hash, role, plan, created_at, "
                "last_login_at, email_verified_at) VALUES (?, ?, '', ?, 'free', ?, ?, ?)",
                (user_id, email, "owner" if first else "member",
                 accounts._now(), accounts._now(), accounts._now()))
            if first and database.table_exists(conn, "research_sessions"):
                try:
                    adopted = conn.execute(
                        "UPDATE research_sessions SET owner_id = ? "
                        "WHERE owner_id IS NULL OR owner_id = ''", (user_id,)).rowcount
                    if adopted:
                        logger.info("First account adopted %d existing sessions", adopted)
                except database.operational_errors():
                    logger.debug("No research_sessions table yet; nothing to adopt.")

        conn.execute(
            "INSERT INTO user_identities (provider, subject, user_id, email, created_at) "
            "VALUES (?, ?, ?, ?, ?)", (provider, subject, user_id, email, accounts._now()))
        conn.commit()
        return accounts._row_to_user(
            conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone())
    finally:
        conn.close()


def has_password(user_id: str, db_path: Path | None = None) -> bool:
    """False for an account that has only ever signed in through a provider."""
    conn = _connect(db_path)
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE user_id = ?",
                           (user_id,)).fetchone()
        return bool(row and row["password_hash"])
    finally:
        conn.close()
