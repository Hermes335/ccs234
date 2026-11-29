"""Single local administrator account for privileged actions.

Viewing and measuring are open to anyone using the browser session. Changing
the allowlist/blocklist, firewall rules or disconnect actions requires signing
in as the administrator. The password is stored only as a salted PBKDF2-SHA256
hash; sessions are random tokens held in memory and expire after inactivity.

This protects the app's own controls. Anyone with access to this Windows account
can still delete the credential file to reset it; that is documented, not hidden.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

from .access import default_path

ITERATIONS = 260_000
SESSION_IDLE_SECONDS = 30 * 60
MAX_FAILURES, LOCKOUT_SECONDS = 5, 30
USERNAME = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")


def credential_path():
    return default_path().with_name("admin.json")


def hash_password(password, salt, iterations=ITERATIONS):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()


def validate_new_credentials(username, password):
    username = str(username or "").strip()
    password = str(password or "")
    if not USERNAME.fullmatch(username):
        raise ValueError("Username must be 3-32 letters, numbers, dots, dashes or underscores.")
    if len(password) < 8 or len(password) > 128:
        raise ValueError("Password must be 8-128 characters.")
    if password.lower() == username.lower():
        raise ValueError("Password must differ from the username.")
    return username, password


class AdminAuth:
    def __init__(self, path=None, clock=time.monotonic):
        self.path = Path(path) if path else credential_path()
        self.clock = clock
        self.lock = threading.Lock()
        self.sessions = {}  # token -> last-seen time
        self.failures, self.locked_until = 0, 0.0

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if {"username", "salt", "hash", "iterations"} <= data.keys() else None
        except (OSError, ValueError, AttributeError):
            return None

    def configured(self):
        return self._read() is not None

    def username(self):
        data = self._read()
        return data["username"] if data else ""

    def setup(self, username, password):
        username, password = validate_new_credentials(username, password)
        with self.lock:
            if self._read() is not None:
                raise PermissionError("An administrator account already exists. Sign in instead.")
            salt = secrets.token_bytes(16)
            record = {"version": 1, "username": username, "salt": salt.hex(),
                      "iterations": ITERATIONS, "hash": hash_password(password, salt)}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(json.dumps(record, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
            return self._new_session()

    def login(self, username, password):
        with self.lock:
            now = self.clock()
            if now < self.locked_until:
                raise PermissionError(f"Too many failed attempts. Try again in {int(self.locked_until - now) + 1} s.")
            data = self._read()
            if data is None:
                raise PermissionError("No administrator account exists yet. Create one first.")
            expected = data["hash"]
            supplied = hash_password(str(password or ""), bytes.fromhex(data["salt"]), int(data["iterations"]))
            # Compare both fields without short-circuiting on the username.
            ok_user = hmac.compare_digest(str(username or "").strip().lower(), data["username"].lower())
            ok_pass = hmac.compare_digest(supplied, expected)
            if not (ok_user and ok_pass):
                self.failures += 1
                if self.failures >= MAX_FAILURES:
                    self.failures, self.locked_until = 0, now + LOCKOUT_SECONDS
                raise PermissionError("Incorrect username or password.")
            self.failures = 0
            return self._new_session()

    def _new_session(self):
        token = secrets.token_urlsafe(32)
        self.sessions[token] = self.clock()
        return token

    def check(self, token):
        """True for a live session; refreshes its idle timer."""
        if not token:
            return False
        with self.lock:
            seen = self.sessions.get(token)
            now = self.clock()
            if seen is None:
                return False
            if now - seen > SESSION_IDLE_SECONDS:
                del self.sessions[token]
                return False
            self.sessions[token] = now
            return True

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def change_password(self, token, current, new):
        if not self.check(token):
            raise PermissionError("Sign in as administrator first.")
        data = self._read()
        username, new = validate_new_credentials(data["username"], new)
        if not hmac.compare_digest(hash_password(str(current or ""), bytes.fromhex(data["salt"]), int(data["iterations"])), data["hash"]):
            raise PermissionError("Current password is incorrect.")
        salt = secrets.token_bytes(16)
        data.update(salt=salt.hex(), iterations=ITERATIONS, hash=hash_password(new, salt))
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(temporary, self.path)
        with self.lock:  # Sign out every other session.
            self.sessions = {token: self.clock()}
