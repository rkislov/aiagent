"""MCP Streamable HTTP client for a single explicitly configured public endpoint."""
import asyncio
from urllib.parse import urlsplit

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import PaginatedRequestParams

from .web_read import public_address


MAX_RESPONSE = 2_000_000
MAX_TOOLS = 256


def mcp_url(value):
    endpoint = urlsplit(value)
    if (endpoint.scheme != 'https' or not endpoint.hostname or endpoint.username is not None
            or endpoint.fragment or '\\' in value or any(char.isspace() for char in value)):
        raise ValueError('Укажите конечный публичный HTTPS-адрес MCP без логина и пароля в URL')
    if endpoint.port is not None and not 1 <= endpoint.port <= 65535:
        raise ValueError('Недопустимый порт MCP')
    return str(httpx2.URL(value))


class _BoundedStream(httpx2.AsyncByteStream):
    def __init__(self, stream):
        self.stream = stream

    async def __aiter__(self):
        remaining = MAX_RESPONSE
        async for part in self.stream:
            remaining -= len(part)
            if remaining < 0:
                raise ValueError('Ответ MCP превышает 2 МБ')
            yield part

    async def aclose(self):
        await self.stream.aclose()


class PinnedMCPTransport(httpx2.AsyncHTTPTransport):
    def __init__(self, endpoint, address):
        super().__init__(trust_env=False)
        self.endpoint = httpx2.URL(endpoint)
        self.address = address

    async def handle_async_request(self, request):
        if request.url != self.endpoint:
            raise ValueError('MCP может обращаться только к настроенному адресу')
        # Connect to the checked IP, but verify TLS and send Host for the configured domain.
        headers = httpx2.Headers(request.headers)
        headers['Host'] = self.endpoint.netloc.decode('ascii')
        headers['Accept-Encoding'] = 'identity'
        pinned = httpx2.Request(request.method, request.url.copy_with(host=self.address),
                                headers=headers, stream=request.stream,
                                extensions={**request.extensions, 'sni_hostname': self.endpoint.raw_host.decode('ascii')})
        response = await super().handle_async_request(pinned)
        if response.status_code in {301, 302, 303, 307, 308}:
            await response.aclose()
            raise ValueError('Укажите конечный HTTPS-адрес MCP без переадресации')
        if response.headers.get('content-encoding', 'identity').lower() != 'identity':
            await response.aclose()
            raise ValueError('Сервер MCP прислал неподдерживаемое сжатие')
        response.stream = _BoundedStream(response.stream)
        return response


async def _exchange(url, token, operation):
    endpoint = httpx2.URL(mcp_url(url))
    try:
        address = await asyncio.to_thread(public_address, endpoint.raw_host.decode('ascii'), endpoint.port or 443)
    except (ValueError, OSError):
        raise ValueError('Адрес MCP должен разрешаться в публичный IP') from None
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    async with httpx2.AsyncClient(transport=PinnedMCPTransport(str(endpoint), address), headers=headers,
                                 timeout=httpx2.Timeout(10, read=25), trust_env=False) as client:
        async with streamable_http_client(str(endpoint), http_client=client) as (reader, writer):
            async with ClientSession(reader, writer, read_timeout_seconds=25) as session:
                await session.initialize()
                return await operation(session)


def exchange(url, token, operation):
    async def run():
        async with asyncio.timeout(40):
            return await _exchange(url, token, operation)
    try:
        return asyncio.run(run())
    except TimeoutError:
        raise ValueError('Сервер MCP не ответил вовремя') from None
    except ValueError:
        raise
    except Exception:
        raise ValueError('Не удалось выполнить запрос MCP. Проверьте адрес Streamable HTTP и токен доступа.') from None


async def list_tools(session):
    cursor = None
    seen = set()
    tools = []
    for _ in range(32):
        page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor) if cursor else None)
        tools.extend(page.tools)
        if len(tools) > MAX_TOOLS:
            raise ValueError('Каталог MCP превышает 256 инструментов')
        cursor = page.next_cursor
        if not cursor:
            return tools
        if cursor in seen:
            break
        seen.add(cursor)
    raise ValueError('Сервер MCP не завершил выдачу каталога')
