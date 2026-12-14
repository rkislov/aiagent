from contextlib import contextmanager
from types import SimpleNamespace
import ssl

import pyotp
import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.directory_auth import Directory, DirectoryConfig, DirectoryError
from superagent.web.app import create_app


def test_directory_accounts_are_separate_and_revocable(platform, monkeypatch):
    identifier = b"stable-identifier"

    class FakeDirectory:
        config = SimpleNamespace(id="company")
        available = True

        def authenticate(self, username, password):
            return identifier if username in {"roman", "roman-renamed"} and password == "ok" else None

        def active(self, key):
            return self.available and key == identifier

    directory = FakeDirectory()
    monkeypatch.setattr(Directory, "configured", lambda: directory)
    auth = Auth(platform.root)
    with pytest.raises(ValueError, match="локального администратора"):
        auth.login("ldap:roman", "ok")
    auth.create("roman", "local-admin-password", bootstrap=True)
    with pytest.raises(ValueError, match="Неверный"):
        auth.login("LDAP:RoMaN", "local-admin-password")
    challenge = auth.login("LDAP:RoMaN", "ok")
    token, _ = auth.verify(challenge["challenge"], pyotp.TOTP(challenge["secret"]).now())
    corporate = auth.user(token)
    assert corporate["username"] == "ldap:roman" and not corporate["admin"]
    assert not auth.login("ldap:roman-renamed", "ok")["enroll"]
    assert auth.user(token)["id"] == corporate["id"]
    assert auth.user(token)["username"] == "ldap:roman-renamed"
    with pytest.raises(ValueError, match="корпоративном каталоге"):
        auth.change_password(corporate["id"], "ok", "123456", "other-long-password")
    directory.available = False
    auth._directory_checks.clear()
    assert auth.user(token) is None
    assert auth.login("roman", "local-admin-password")["enroll"]
    with TestClient(create_app(platform), base_url="http://localhost") as client:
        assert client.get("/api/auth/state").json()["directory_enabled"]
        client.cookies.set("session", token)
        assert client.get("/api/workspace").status_code == 401


@pytest.mark.parametrize(("kind", "username", "identifier"), [
    ("ad", "sAMAccountName", "objectGUID"),
    ("samba-ad", "sAMAccountName", "objectGUID"),
    ("freeipa", "uid", "ipaUniqueID"),
])
def test_ldap_requires_tls_and_searches_by_stable_id(tmp_path, monkeypatch, kind, username, identifier):
    cert = tmp_path / "ca"
    cert.touch()
    secret = tmp_path / "secret"
    secret.write_text("test-only\n")
    secret.chmod(0o600)
    config = DirectoryConfig(id="company", type=kind, url="ldaps://directory.example.test",
                             base_dn="dc=example,dc=test", bind_dn="cn=aiagent,dc=example,dc=test",
                             ca_file=str(cert), bind_password_file=str(secret),
                             access_group_dn="cn=ai-access,dc=example,dc=test")
    directory = Directory(config)
    assert directory.server.ssl and directory.server.tls.validate == ssl.CERT_REQUIRED
    with pytest.raises(DirectoryError, match="LDAPS"):
        Directory(config.model_copy(update={"url": "ldap://directory.example.test"}))

    uid = b"stable-id\x00"
    dn = "uid=test,dc=example,dc=test"

    class Entry(dict):
        entry_dn = dn

    class Connection:
        entries = [Entry({identifier: SimpleNamespace(raw_values=[uid])})]
        result = {"result": 0}
        searches = []

        def search(self, base, query, **kwargs):
            self.searches.append(query)

    conn = Connection()

    @contextmanager
    def connect(user, password):
        assert (user, password) in {(config.bind_dn, "test-only"), (dn, "password")}
        yield conn

    monkeypatch.setattr(directory, "connection", connect)
    assert directory.authenticate("test*user", "password") == uid
    assert f"({username}=test\\2auser)" in conn.searches[0]
    assert "(memberOf=cn=ai-access,dc=example,dc=test)" in conn.searches[0]
    assert directory.active(uid)
    assert f"({identifier}=\\73\\74\\61" in conn.searches[1]
    conn.entries *= 2
    assert directory.authenticate("test", "password") is None
