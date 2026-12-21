"""Optional LDAP identity provider configured by the server operator."""
import logging
import os
import ssl
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field

LOG = logging.getLogger(__name__)
DIRECTORY_HASH = "!directory"


class DirectoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,39}$")
    type: Literal["ad", "freeipa", "samba-ad"]
    url: str
    ca_file: str
    base_dn: str = Field(min_length=1)
    bind_dn: str = Field(min_length=1)
    bind_password_file: str
    access_group_dn: str | None = None

    @property
    def account_fields(self):
        if self.type == "freeipa":
            return "uid", "ipaUniqueID", "(objectClass=posixAccount)(!(nsAccountLock=TRUE))"
        return ("sAMAccountName", "objectGUID",
                "(objectCategory=person)(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2))")


class DirectoryError(ValueError):
    pass


class Directory:
    @classmethod
    def configured(cls):
        filename = os.environ.get("AIAGENT_LDAP_CONFIG")
        if not filename:
            return None
        try:
            return cls(DirectoryConfig.model_validate(yaml.safe_load(Path(filename).read_text())))
        except Exception as exc:
            # Invalid directory configuration must leave emergency local sign-in available.
            LOG.error("Directory configuration rejected (%s)", type(exc).__name__)
            return None

    def __init__(self, config, *, bind_password=None, ca_pem=None):
        from ldap3 import Server, Tls
        endpoint = urlsplit(config.url)
        if (endpoint.scheme != "ldaps" or not endpoint.hostname or endpoint.username is not None
                or endpoint.password is not None or endpoint.path not in ("", "/")
                or endpoint.query or endpoint.fragment):
            raise DirectoryError("Для корпоративного подключения нужен адрес LDAPS")
        self._password = bind_password
        self.config = config
        if bind_password is None:
            ca = Path(config.ca_file)
            secret = Path(config.bind_password_file)
            if not ca.is_absolute() or not ca.is_file() or not secret.is_absolute() or not secret.is_file():
                raise DirectoryError("Не найдены CA или файл пароля каталога")
            if secret.stat().st_mode & 0o077:
                raise DirectoryError("Файл пароля каталога должен быть доступен только владельцу")
            tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=str(ca))
        else:
            tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_data=ca_pem or None)
        self.server = Server(endpoint.hostname, port=endpoint.port or 636, use_ssl=True, tls=tls, connect_timeout=4)

    @contextmanager
    def connection(self, dn, password):
        from ldap3 import Connection
        from ldap3.core.exceptions import LDAPException
        # ldap3 treats a bind with an empty password as unauthenticated.
        if not password or "\x00" in password:
            yield None
            return
        try:
            conn = Connection(self.server, user=dn, password=password, auto_referrals=False,
                              receive_timeout=5, read_only=True, raise_exceptions=False)
            try:
                yield conn if conn.bind() else None
            finally:
                conn.unbind()
        except (LDAPException, OSError):
            raise DirectoryError("Корпоративный каталог временно недоступен") from None

    def service_password(self):
        if self._password is not None:
            return self._password
        try:
            return Path(self.config.bind_password_file).read_text().rstrip("\r\n")
        except OSError:
            raise DirectoryError("Корпоративный каталог временно недоступен") from None

    def check(self):
        from ldap3 import BASE
        with self.connection(self.config.bind_dn, self.service_password()) as conn:
            if conn is None:
                raise DirectoryError("Каталог отклонил вход служебной учётной записи")
            for dn, label in [(self.config.base_dn, "базовый DN"), (self.config.access_group_dn, "DN группы")]:
                if dn and not conn.search(dn, "(objectClass=*)", search_scope=BASE,
                                          attributes=["1.1"], time_limit=4):
                    raise DirectoryError(f"Недоступен {label}. Проверьте путь и права чтения")

    def find(self, attribute, value):
        from ldap3.utils.conv import escape_filter_chars
        login, identifier, restrictions = self.config.account_fields
        group = self.config.access_group_dn
        if group:
            restrictions += "(memberOf=" + escape_filter_chars(group) + ")"
        query = f"(&{restrictions}({attribute}={value}))"
        with self.connection(self.config.bind_dn, self.service_password()) as conn:
            if conn is None:
                raise DirectoryError("Корпоративный каталог временно недоступен")
            conn.search(self.config.base_dn, query, attributes=[login, identifier] + ([] if self.config.type == "freeipa" else ["accountExpires"]),
                        size_limit=2, time_limit=4)
            if conn.result.get("result") == 4:
                return None
            if conn.result.get("result") != 0:
                raise DirectoryError("Корпоративный каталог временно недоступен")
            if len(conn.entries) != 1:
                return None
            entry = conn.entries[0]
            raw_ids = entry[identifier].raw_values if identifier in entry else []
            if len(raw_ids) != 1 or not 1 <= len(raw_ids[0]) <= 64:
                return None
            if self.config.type != "freeipa" and "accountExpires" in entry:
                expiration = entry["accountExpires"].raw_values
                if expiration and expiration[0] not in (b"0", b"9223372036854775807"):
                    if not expiration[0].isdigit() or int(expiration[0]) <= int((time.time() + 11644473600) * 10_000_000):
                        return None
            return entry.entry_dn, raw_ids[0]

    def authenticate(self, username, password):
        from ldap3.utils.conv import escape_filter_chars
        entry = self.find(self.config.account_fields[0], escape_filter_chars(username))
        if entry:
            dn, identifier = entry
            with self.connection(dn, password) as conn:
                if conn is not None:
                    return identifier
        return None

    def active(self, identifier):
        binary_filter_value = "".join(f"\\{byte:02x}" for byte in identifier)
        return bool(self.find(self.config.account_fields[1], binary_filter_value))
