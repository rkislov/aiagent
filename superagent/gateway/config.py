from __future__ import annotations

import os
import re
from ipaddress import ip_address
from pathlib import Path

import yaml
from pydantic import ConfigDict, Field, PrivateAttr, SecretStr, field_validator, model_validator
from typing import Annotated, Literal
from urllib.parse import urlsplit

from .models import StrictModel


def endpoint_url(value: str) -> str:
    if value:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("Use an http(s) URL without embedded credentials or fragment")
    return value.rstrip("/")


TokenRate = Annotated[float, Field(strict=True, ge=0, le=1_000_000_000, allow_inf_nan=False)]


class ModelRoutingSettings(StrictModel):
    """Overrides for one exact model ID. Costs are USD per million tokens."""

    enabled: bool = Field(default=True, strict=True)
    quality: Literal["auto", "light", "standard", "advanced"] = "auto"
    speed_ms: int | None = Field(default=None, strict=True, ge=1, le=3_600_000)
    input_usd: TokenRate | None = None
    output_usd: TokenRate | None = None
    vision: bool | None = Field(default=None, strict=True)
    trusted: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def paired_rates(self):
        if (self.input_usd is None) != (self.output_usd is None):
            raise ValueError("Укажите обе цены за входные и выходные токены или оставьте обе пустыми.")
        return self


class ProviderConfig(StrictModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    type: Literal["openai", "anthropic", "ollama", "demo"] = "openai"
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str | None = "OPENAI_API_KEY"
    api_key: SecretStr | None = None
    models: list[str] = Field(default_factory=list)
    verify_tls: bool = True
    privacy_model: str | None = Field(default=None, min_length=1, max_length=256)
    privacy_server: bool = False
    routing: dict[str, ModelRoutingSettings] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_routing(self):
        if not self.routing:
            return self
        from superagent.core.providers.capabilities import supports_autoroute
        available = set(self.models)
        if self.type == "demo" or not self.base_url or any(
            name not in available or not supports_autoroute(self, name)
            for name in self.routing
        ):
            raise ValueError("Для автовыбора укажите текстовую модель из списка этого подключения.")
        return self

    def keyless_routing(self, model: str) -> bool:
        # A local OpenAI-compatible server may intentionally use no API key.
        return (self.type == "openai" and model in self.routing and self.routing[model].enabled
                and urlsplit(self.base_url).hostname not in ("api.openai.com", "api.deepseek.com"))

    def refresh_models(self, models: list[str]) -> None:
        # A model that disappears must not regain its old trust if it returns later.
        self.models = models
        available = set(models)
        self.routing = {name: entry for name, entry in self.routing.items() if name in available}

    def browser_ollama(self):
        # Preserve direct browser access for existing loopback Ollama connections.
        return self.type == "ollama" and not self.privacy_server and bool(re.fullmatch(
            r"http://(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", self.base_url
        ))

    @model_validator(mode="after")
    def check_privacy_model(self):
        if self.privacy_model is None:
            return self
        if self.browser_ollama():
            if (urlsplit(self.base_url).port == 0 or "cloud" in self.privacy_model.lower()
                    or not re.fullmatch(r"[a-zA-Z0-9._/-]+(?::[a-zA-Z0-9._-]+)?", self.privacy_model)):
                raise ValueError("Выберите локальную модель Ollama.")
        else:
            from superagent.core.providers.capabilities import supports_chat
            if (self.type == "demo" or not self.base_url or not self.privacy_model.strip()
                    or self.privacy_model not in self.models or not supports_chat(self, self.privacy_model)):
                raise ValueError("Для обезличивания выберите текстовую модель из списка подключения.")
        return self

    _url = field_validator("base_url")(endpoint_url)

    def key(self) -> str:
        return (os.environ.get(self.api_key_env, "") if self.api_key_env else "") or (self.api_key.get_secret_value() if self.api_key else "")


class SearchConfig(StrictModel):
    enabled: bool = False
    engine: Literal["tavily", "brave", "searxng"] = "tavily"
    base_url: str = "https://api.tavily.com"
    api_key_env: str | None = "TAVILY_API_KEY"
    api_key: SecretStr | None = None
    _url = field_validator("base_url")(endpoint_url)

    def key(self):
        return (os.environ.get(self.api_key_env, "") if self.api_key_env else "") or (self.api_key.get_secret_value() if self.api_key else "")


class PasswordConnection(StrictModel):
    enabled: bool = False
    username: str = ""
    password_env: str | None = None
    password: SecretStr | None = None

    def key(self):
        return (os.environ.get(self.password_env, "") if self.password_env else "") or (self.password.get_secret_value() if self.password else "")


class IMAPConfig(PasswordConnection):
    host: str = ""
    port: int = Field(default=993, ge=1, le=65535)
    security: Literal["tls", "starttls"] = "tls"
    folders: list[str] = Field(default_factory=lambda: ["INBOX"])
    password_env: str | None = "IMAP_PASSWORD"

    @model_validator(mode="after")
    def valid_connection(self):
        if any(c in self.host + self.username + "".join(self.folders) for c in "\r\n\x00"):
            raise ValueError("В адресе сервера, логине и именах папок запрещены управляющие символы")
        if self.enabled and (not self.host or not self.username or not self.folders):
            raise ValueError("Для IMAP укажите сервер, логин и хотя бы одну папку")
        return self


class CalDAVConfig(PasswordConnection):
    url: str = ""
    password_env: str | None = "CALDAV_PASSWORD"
    calendars: list[str] = Field(default_factory=list)
    _url = field_validator("url")(endpoint_url)

    @model_validator(mode="after")
    def valid_connection(self):
        if self.enabled and (not self.url or not self.username):
            raise ValueError("Для CalDAV укажите адрес сервера и логин")
        return self


class GoogleAPIConfig(StrictModel):
    enabled: bool = False
    client_id: str = Field(default='', max_length=300)
    client_secret: SecretStr | None = None
    refresh_token: SecretStr | None = None

    def key(self):
        return self.refresh_token.get_secret_value() if self.refresh_token else ''

    @model_validator(mode='after')
    def credentials(self):
        if self.enabled and not (self.client_id and self.client_secret and self.refresh_token):
            raise ValueError('Укажите Client ID, Client Secret и refresh token Google')
        return self


MICROSOFT_GUID = r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'


class ExchangeOnlineConfig(StrictModel):
    enabled: bool = False
    allow_writes: bool = Field(default=False, strict=True)
    tenant_id: str = Field(default='organizations', pattern=rf'^(organizations|{MICROSOFT_GUID})$')
    client_id: str = Field(default='', max_length=36)
    client_secret: SecretStr | None = None
    refresh_token: SecretStr | None = None

    def key(self):
        return self.refresh_token.get_secret_value() if self.refresh_token else ''

    @model_validator(mode='after')
    def credentials(self):
        if self.client_id and not re.fullmatch(MICROSOFT_GUID, self.client_id):
            raise ValueError('Укажите Client ID приложения Microsoft Entra в формате UUID')
        if self.enabled and not (self.client_id and self.client_secret and self.refresh_token):
            raise ValueError('Сначала войдите в рабочую учётную запись Microsoft')
        return self


class ExchangeServerConfig(PasswordConnection):
    url: str = Field(default='', max_length=512)
    auth_mode: Literal['auto', 'ntlm', 'basic'] = 'auto'

    @field_validator('url')
    @classmethod
    def ews_endpoint(cls, value):
        if not value:
            return value
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
                or parsed.port not in (None, 443) or parsed.query or parsed.fragment
                or parsed.path.rstrip('/').lower() not in ('', '/ews/exchange.asmx')
                or any(c.isspace() or c in '\\' for c in value)):
            raise ValueError('Укажите HTTPS-адрес Exchange или /EWS/Exchange.asmx на порту 443')
        return 'https://' + parsed.netloc + '/EWS/Exchange.asmx'

    @model_validator(mode='after')
    def credentials(self):
        if self.enabled and not (self.url and self.username and self.key()):
            raise ValueError('Укажите сервер Exchange, логин и пароль')
        return self


class RSSFeed(StrictModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    url: str = Field(min_length=1)
    _url = field_validator("url")(endpoint_url)


class RSSConfig(StrictModel):
    enabled: bool = False
    feeds: list[RSSFeed] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def unique_feeds(self):
        if len({f.name for f in self.feeds}) != len(self.feeds):
            raise ValueError("У каждой RSS-ленты должно быть уникальное имя")
        return self


class SSHConfig(PasswordConnection):
    host: str = ''
    port: int = Field(default=22,ge=1,le=65535)
    host_key_sha256: str = ''
    commands: list[str] = Field(default_factory=lambda:['uptime','df -h','free -m'])


class OneCConfig(PasswordConnection):
    url: str = ''
    entities: list[str] = Field(default_factory=list)
    _url = field_validator('url')(endpoint_url)


class WorkConnection(PasswordConnection):
    url: str = ''
    _url = field_validator('url')(endpoint_url)

    @model_validator(mode='after')
    def configured_url(self):
        if self.enabled and not self.url: raise ValueError('Укажите адрес сервиса')
        from urllib.parse import urlsplit
        if self.url and urlsplit(self.url).query: raise ValueError('Адрес сервиса должен быть без query-параметров')
        return self


class AtlassianConfig(WorkConnection):
    edition: Literal['cloud','server'] = 'cloud'
    auth_mode: Literal['basic','bearer'] = 'basic'


class RedmineConfig(WorkConnection):
    auth_mode: Literal['basic','api_key'] = 'basic'


class BitrixConfig(WorkConnection):
    crm_enabled: bool = False

    @model_validator(mode='after')
    def webhook_config(self):
        if '/rest/' in self.url or self.url.endswith('/rest'):
            raise ValueError('Укажите только адрес портала; ID пользователя — в username, токен webhook — в password')
        if self.enabled and not self.username.isdigit(): raise ValueError('ID пользователя webhook должен быть числом')
        return self


class ShodanConfig(StrictModel):
    enabled: bool = False
    api_key: SecretStr | None = None
    inventory: dict[str, list[Annotated[int, Field(strict=True, ge=1, le=65535)]]] = Field(default_factory=dict, max_length=10)

    @field_validator('inventory')
    @classmethod
    def public_addresses(cls, value):
        inventory = {}
        for raw, ports in value.items():
            try:
                address = ip_address(raw)
            except ValueError:
                raise ValueError('Указывайте отдельные публичные IP-адреса в инвентаре Shodan') from None
            if not address.is_global or address.is_multicast or '%' in raw:
                raise ValueError('Указывайте отдельные публичные IP-адреса в инвентаре Shodan')
            address = str(address)
            if address in inventory or len(ports) > 100:
                raise ValueError('Укажите каждый IP один раз и до 100 ожидаемых портов')
            inventory[address] = sorted(set(ports))
        return inventory

    def key(self):
        return self.api_key.get_secret_value().strip() if self.api_key else ''


class GarantBrowserLogin(StrictModel):
    key_id: str = Field(pattern=r'^[a-f0-9-]{36}$')
    wrapped_key: str = Field(pattern=r'^[A-Za-z0-9+/]{342}==$')
    iv: str = Field(pattern=r'^[A-Za-z0-9+/]{16}$')
    ciphertext: str = Field(min_length=24, max_length=4600, pattern=r'^[A-Za-z0-9+/]+={0,2}$')


class GarantConfig(StrictModel):
    enabled: bool = False
    auth_mode: Literal['browser', 'api'] = 'browser'
    api_key: SecretStr | None = None
    browser_login: GarantBrowserLogin | None = None

    @model_validator(mode='before')
    @classmethod
    def preserve_api_connections(cls, value):
        if isinstance(value, dict) and 'auth_mode' not in value and value.get('api_key'):
            return {**value, 'auth_mode': 'api'}
        return value

    def key(self):
        return self.api_key.get_secret_value().strip() if self.api_key else ''


class Connections(StrictModel):
    jira: AtlassianConfig = Field(default_factory=AtlassianConfig)
    confluence: AtlassianConfig = Field(default_factory=AtlassianConfig)
    redmine: RedmineConfig = Field(default_factory=RedmineConfig)
    bitrix24: BitrixConfig = Field(default_factory=BitrixConfig)
    one_c: OneCConfig = Field(default_factory=OneCConfig)
    ssh: SSHConfig = Field(default_factory=SSHConfig)
    search: SearchConfig = Field(default_factory=SearchConfig)
    shodan: ShodanConfig = Field(default_factory=ShodanConfig)
    garant: GarantConfig = Field(default_factory=GarantConfig)
    imap: IMAPConfig = Field(default_factory=IMAPConfig)
    caldav: CalDAVConfig = Field(default_factory=CalDAVConfig)
    rss: RSSConfig = Field(default_factory=RSSConfig)
    gmail: IMAPConfig = Field(default_factory=lambda: IMAPConfig(host='imap.gmail.com', password_env=None))
    yandex_mail: IMAPConfig = Field(default_factory=lambda: IMAPConfig(host='imap.yandex.ru', password_env=None))
    mailru_mail: IMAPConfig = Field(default_factory=lambda: IMAPConfig(host='imap.mail.ru', password_env=None))
    yandex_calendar: CalDAVConfig = Field(default_factory=lambda: CalDAVConfig(url='https://caldav.yandex.ru', password_env=None))
    mailru_calendar: CalDAVConfig = Field(default_factory=lambda: CalDAVConfig(url='https://calendar.mail.ru', password_env=None))
    yandex_disk: PasswordConnection = Field(default_factory=PasswordConnection)
    mailru_cloud: PasswordConnection = Field(default_factory=PasswordConnection)
    google_calendar: GoogleAPIConfig = Field(default_factory=GoogleAPIConfig)
    google_drive: GoogleAPIConfig = Field(default_factory=GoogleAPIConfig)
    exchange_online: ExchangeOnlineConfig = Field(default_factory=ExchangeOnlineConfig)
    exchange_server: ExchangeServerConfig = Field(default_factory=ExchangeServerConfig)


class ChannelConfig(StrictModel):
    type: Literal['telegram', 'mattermost', 'xmpp']
    agent: str = 'office_assistant'
    model: str = Field(default='demo:office', pattern=r'^[a-z][a-z0-9_-]*:.+$')
    enabled: bool = False
    url: str = ''
    username: str = ''
    secret_env: str | None = None
    secret: SecretStr | None = None
    allowed: list[str] = Field(default_factory=list)
    owner_user_id: str = ''
    allow_direct_messages: bool = False
    command_trigger: str = Field(default='ai', pattern=r'^[a-z][a-z0-9_-]{0,31}$')

    @model_validator(mode='after')
    def normalize_address(self):
        if self.type == 'mattermost' and self.url:
            self.url = endpoint_url(self.url if '://' in self.url else 'https://' + self.url)
        return self

    def key(self):
        return (os.environ.get(self.secret_env, '') if self.secret_env else '') or (self.secret.get_secret_value() if self.secret else '')


class EmbeddingConfig(StrictModel):
    enabled: bool = False
    provider: str = Field(default='openai',min_length=1,max_length=64)
    model: str = Field(default='text-embedding-3-small',min_length=1,max_length=256)
    dimensions: int = Field(default=0,ge=0,le=8192)


class ImageGenerationConfig(StrictModel):
    enabled: bool = True
    provider: str = 'openai'
    model: str = 'gpt-image-2.5-sunburst'


class Config(StrictModel):
    # Provider validators receive a dict that can include credentials restored at save time.
    model_config = ConfigDict(hide_input_in_errors=True)
    _model_pool: dict = PrivateAttr(default_factory=dict)
    _health_root: Path | None = PrivateAttr(default=None)
    _health_owner: str | None = PrivateAttr(default=None)
    _policy_lookup: object = PrivateAttr(default=None)
    _shared_privacy_models: tuple[tuple[str, ProviderConfig], ...] | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def one_privacy_model(self):
        if sum(p.privacy_model is not None for p in self.providers.values()) > 1:
            raise ValueError("Выберите одно подключение для приватных процессов.")
        return self

    def privacy_models(self):
        if self._shared_privacy_models is not None:
            return self._shared_privacy_models
        return tuple((name, p) for name, p in self.providers.items() if p.privacy_model)

    _record_usage = PrivateAttr(default=None)
    _budget_operations = PrivateAttr(default=None)
    embeddings: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    image_generation: ImageGenerationConfig = Field(default_factory=ImageGenerationConfig)
    web_hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1", "[::1]"])
    channels: dict[str, ChannelConfig] = Field(default_factory=dict)
    connections: Connections = Field(default_factory=Connections)
    providers: dict[str, ProviderConfig] = Field(default_factory=lambda: {
        "openai": ProviderConfig(models=["gpt-4o-mini"]),
        "deepseek": ProviderConfig(base_url="https://api.deepseek.com", api_key_env="DEEPSEEK_API_KEY", models=["deepseek-flash", "deepseek-v4-pro"]),
        "anthropic": ProviderConfig(type="anthropic", base_url="https://api.anthropic.com", api_key_env="ANTHROPIC_API_KEY", models=["claude-sonnet-4-5"]),
        "ollama": ProviderConfig(type="ollama", base_url="http://localhost:11434", api_key_env=None, models=["qwen3:8b"]),
        "demo": ProviderConfig(type="demo", api_key_env=None, models=["office"]),
    })
    skill_timeout: float = Field(default=60, gt=0, le=600)
    model_timeout: float = Field(default=120, gt=0, le=600)
    confirmation_timeout: float = Field(default=300, gt=0, le=3600)
    context_turns: int = Field(default=20, ge=1, le=500)
    audit_max_bytes: int = Field(default=5_000_000, ge=1024)
    audit_backups: int = Field(default=3, ge=1, le=100)
    audit_retention_days: int = Field(default=30, ge=1, le=3650)
    audit_db_max_bytes: int = Field(default=64 * 1024**2, ge=1024**2)
    audit_total_max_bytes: int = Field(default=256 * 1024**2, ge=1024**2)


def load_config(root: Path) -> Config:
    path = root / "config.yaml"
    return Config.model_validate(yaml.safe_load(path.read_text()) or {}) if path.exists() else Config()



def credential_entries(config):
    return [*config.providers.values(), *[value for _,value in config.connections if hasattr(value,'key')], *config.channels.values()]
