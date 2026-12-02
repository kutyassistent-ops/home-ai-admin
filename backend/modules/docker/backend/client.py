"""Клиент Docker Engine API.

Модуль поддерживает три транспорта:

* ``http`` — Docker API через ограниченный socket proxy или HTTPS.
  Удалённый HTTP запрещён, а для удалённого HTTPS обязательна
  авторизация токеном или клиентским сертификатом.
* ``unix`` — Unix-сокет. Прямой ``docker.sock`` даёт полные права,
  поэтому в описании настроек рекомендуется ограниченный proxy.
* ``ssh`` — выполнение фиксированного набора команд ``docker`` на
  удалённом хосте. Проверка ключа SSH-хоста обязательна.

Клиент не возвращает наружу переменные окружения контейнеров, сырые
заголовки и секреты. Логи и ответы Docker API считаются недоверенными.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import ssl
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.errors import AppError
from backend.core.module_settings import get_setting

DEFAULT_TIMEOUT = 10
MAX_TIMEOUT = 60
DEFAULT_LOG_LINES = 100
MIN_LOG_LINES = 10
MAX_LOG_LINES = 1000
MAX_LOG_BYTES = 128 * 1024
MAX_CONTAINERS = 500
MAX_TEXT = 500

CONTAINER_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
HEADER_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
SSH_HOST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
SSH_USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}

TRANSPORTS = ("http", "unix", "ssh")

SETTING_KEYS = (
    "transport",
    "docker_url",
    "socket_path",
    "api_token",
    "api_token_header",
    "api_token_prefix",
    "verify_tls",
    "allow_insecure_http",
    "ca_cert",
    "client_cert",
    "client_key",
    "ssh_host",
    "ssh_port",
    "ssh_username",
    "ssh_password",
    "ssh_key",
    "ssh_key_passphrase",
    "ssh_known_hosts",
    "timeout_seconds",
    "log_lines",
    "allow_restart",
)


@dataclass(frozen=True)
class DockerConfig:
    transport: str
    base_url: str
    socket_path: str
    api_token: str | None
    api_token_header: str
    api_token_prefix: str
    verify_tls: bool
    allow_insecure_http: bool
    ca_cert: str | None
    client_cert: str | None
    client_key: str | None
    ssh_host: str
    ssh_port: int
    ssh_username: str
    ssh_password: str | None
    ssh_key: str | None
    ssh_key_passphrase: str | None
    ssh_known_hosts: str | None
    timeout: float
    log_lines: int
    allow_restart: bool


def _is_loopback(host: str | None) -> bool:
    return (host or "").strip().casefold() in LOOPBACK_HOSTS


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(value, maximum))


def _secret_text(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def validate_base_url(value: str, *, allow_insecure_http: bool = False) -> str:
    """Проверяет адрес Docker API и запрещает небезопасные схемы.

    Удалённый HTTP по умолчанию отклоняется: токен и данные контейнеров
    не должны идти по сети открытым текстом. Исключение — явно
    включённый ``allow_insecure_http`` для изолированной внутренней сети;
    в этом случае build_config дополнительно требует токен.
    """
    value = (value or "").strip().rstrip("/")
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise AppError(
            "DOCKER_INVALID_URL",
            "Docker API URL должен быть http(s) URL, например https://docker.lan",
            422,
        ) from exc
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        raise AppError(
            "DOCKER_INVALID_URL",
            "Docker API URL должен быть http(s) URL без учётных данных, пути, query и fragment",
            422,
        )
    if (
        parsed.scheme == "http"
        and not _is_loopback(parsed.hostname)
        and not allow_insecure_http
    ):
        raise AppError(
            "DOCKER_INSECURE_URL",
            "Docker API по HTTP разрешён только для 127.0.0.1/localhost. "
            "Для удалённого хоста используйте HTTPS с токеном или клиентским сертификатом.",
            422,
        )
    return value


def validate_container_ref(value: str) -> str:
    """Разрешает только имя или id контейнера без слэшей и пробелов."""
    value = (value or "").strip()
    if not CONTAINER_REF_RE.fullmatch(value):
        raise AppError(
            "DOCKER_INVALID_CONTAINER",
            "Некорректный идентификатор контейнера",
            422,
        )
    return value


def _validate_header(name: str, prefix: str) -> tuple[str, str]:
    name = (name or "").strip()
    if not HEADER_RE.fullmatch(name):
        raise AppError(
            "DOCKER_INVALID_AUTH_HEADER",
            "Имя заголовка токена должно содержать только латиницу, цифры и дефис",
            422,
        )
    if "\r" in prefix or "\n" in prefix or len(prefix) > 64:
        raise AppError(
            "DOCKER_INVALID_AUTH_HEADER",
            "Префикс токена не должен содержать переводы строк",
            422,
        )
    return name, prefix


def _validate_token(token: str) -> str:
    if "\r" in token or "\n" in token or len(token) > 8192:
        raise AppError(
            "DOCKER_INVALID_TOKEN",
            "Токен Docker-прокси содержит недопустимые символы",
            422,
        )
    return token


def build_config(raw: dict[str, Any]) -> DockerConfig:
    """Собирает и валидирует конфигурацию из значений настроек."""
    transport = str(raw.get("transport") or "http").strip().casefold()
    if transport not in TRANSPORTS:
        raise AppError(
            "DOCKER_INVALID_TRANSPORT",
            "Способ подключения должен быть http, unix или ssh",
            422,
        )

    timeout = _clamp(
        _as_int(raw.get("timeout_seconds"), DEFAULT_TIMEOUT), 1, MAX_TIMEOUT
    )
    log_lines = _clamp(
        _as_int(raw.get("log_lines"), DEFAULT_LOG_LINES),
        MIN_LOG_LINES,
        MAX_LOG_LINES,
    )
    allow_restart = bool(raw.get("allow_restart"))

    base_url = ""
    socket_path = ""
    api_token: str | None = None
    api_token_header = "Authorization"
    api_token_prefix = "Bearer "
    verify_tls = bool(raw.get("verify_tls", True))
    allow_insecure_http = bool(raw.get("allow_insecure_http"))
    ca_cert = _secret_text(raw, "ca_cert")
    client_cert = _secret_text(raw, "client_cert")
    client_key = _secret_text(raw, "client_key")
    ssh_host = ""
    ssh_port = 22
    ssh_username = ""
    ssh_password = _secret_text(raw, "ssh_password")
    ssh_key = _secret_text(raw, "ssh_key")
    ssh_key_passphrase = _secret_text(raw, "ssh_key_passphrase")
    ssh_known_hosts = _secret_text(raw, "ssh_known_hosts")

    if transport in ("http", "unix") and (client_cert is None) != (client_key is None):
        raise AppError(
            "DOCKER_TLS_INCOMPLETE",
            "Клиентский сертификат и ключ нужно задать вместе",
            422,
        )

    if transport == "http":
        raw_url = str(raw.get("docker_url") or "").strip()
        if not raw_url:
            raise AppError(
                "DOCKER_NOT_CONFIGURED",
                "Укажите Docker API URL в настройках модуля",
                409,
            )
        base_url = validate_base_url(
            raw_url, allow_insecure_http=allow_insecure_http
        )
        parsed = urlparse(base_url)
        token = _secret_text(raw, "api_token")
        if token:
            api_token = _validate_token(token)
            api_token_header = str(
                raw.get("api_token_header") or "Authorization"
            ).strip()
            prefix_value = raw.get("api_token_prefix")
            api_token_prefix = "Bearer " if prefix_value is None else str(prefix_value)
            api_token_header, api_token_prefix = _validate_header(
                api_token_header, api_token_prefix
            )
        if parsed.scheme == "https":
            if not verify_tls and not _is_loopback(parsed.hostname):
                raise AppError(
                    "DOCKER_TLS_REQUIRED",
                    "Для удалённого Docker API проверку TLS отключать нельзя",
                    422,
                )
            if (
                not _is_loopback(parsed.hostname)
                and api_token is None
                and not (client_cert and client_key)
            ):
                raise AppError(
                    "DOCKER_AUTH_REQUIRED",
                    "Для удалённого Docker API задайте токен прокси или клиентский сертификат",
                    422,
                )
        elif not _is_loopback(parsed.hostname) and api_token is None:
            raise AppError(
                "DOCKER_AUTH_REQUIRED",
                "Для HTTP во внутренней сети обязательно задайте токен Docker-прокси",
                422,
            )
    elif transport == "unix":
        socket_path = str(raw.get("socket_path") or "").strip()
        if not socket_path:
            raise AppError(
                "DOCKER_NOT_CONFIGURED",
                "Укажите путь к Unix-сокету Docker",
                409,
            )
        if os.name != "posix":
            raise AppError(
                "DOCKER_UNIX_UNSUPPORTED",
                "Unix-сокет доступен только на Linux/macOS. Используйте http или ssh.",
                422,
            )
        if (
            "\x00" in socket_path
            or len(socket_path) > 1024
            or not Path(socket_path).is_absolute()
        ):
            raise AppError(
                "DOCKER_INVALID_SOCKET",
                "Путь к Unix-сокету должен быть абсолютным",
                422,
            )
    else:
        ssh_host = str(raw.get("ssh_host") or "").strip()
        if not ssh_host:
            raise AppError(
                "DOCKER_NOT_CONFIGURED",
                "Укажите SSH-хост Docker",
                409,
            )
        if not SSH_HOST_RE.fullmatch(ssh_host) or ssh_host.startswith("-"):
            raise AppError(
                "DOCKER_INVALID_SSH_HOST",
                "Некорректный SSH-хост",
                422,
            )
        ssh_port = _clamp(_as_int(raw.get("ssh_port"), 22), 1, 65535)
        ssh_username = str(raw.get("ssh_username") or "").strip()
        if not ssh_username:
            raise AppError(
                "DOCKER_NOT_CONFIGURED",
                "Укажите SSH-пользователя Docker",
                409,
            )
        if not SSH_USER_RE.fullmatch(ssh_username):
            raise AppError(
                "DOCKER_INVALID_SSH_USER",
                "Некорректное имя SSH-пользователя",
                422,
            )
        if ssh_password is None and ssh_key is None:
            raise AppError(
                "DOCKER_NOT_CONFIGURED",
                "Задайте SSH-пароль или SSH-ключ",
                409,
            )
        if ssh_known_hosts is None:
            raise AppError(
                "DOCKER_SSH_KNOWN_HOSTS_REQUIRED",
                "Для SSH обязательно заполните known_hosts: проверка ключа хоста не отключается",
                422,
            )
        if len(ssh_known_hosts) > 64 * 1024:
            raise AppError(
                "DOCKER_SSH_KNOWN_HOSTS",
                "Файл known_hosts слишком большой",
                422,
            )

    return DockerConfig(
        transport=transport,
        base_url=base_url,
        socket_path=socket_path,
        api_token=api_token,
        api_token_header=api_token_header,
        api_token_prefix=api_token_prefix,
        verify_tls=verify_tls,
        allow_insecure_http=allow_insecure_http,
        ca_cert=ca_cert,
        client_cert=client_cert,
        client_key=client_key,
        ssh_host=ssh_host,
        ssh_port=ssh_port,
        ssh_username=ssh_username,
        ssh_password=ssh_password,
        ssh_key=ssh_key,
        ssh_key_passphrase=ssh_key_passphrase,
        ssh_known_hosts=ssh_known_hosts,
        timeout=float(timeout),
        log_lines=log_lines,
        allow_restart=allow_restart,
    )


async def _read_settings(session: AsyncSession) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in SETTING_KEYS:
        result[key] = await get_setting(session, "docker", key)
    return result


async def load_config(session: AsyncSession) -> DockerConfig:
    return build_config(await _read_settings(session))


async def describe_config(session: AsyncSession) -> dict[str, Any]:
    """Безопасное описание настроек без секретов.

    Возвращает ``configured=false`` и текст ошибки, если настройки
    неполные или небезопасные. Секреты и пароли сюда не попадают.
    """
    raw = await _read_settings(session)
    try:
        config = build_config(raw)
        error = None
    except AppError as exc:
        config = None
        error = str(exc)

    transport = str(raw.get("transport") or "http").strip().casefold()
    base_url = ""
    allow_insecure_http = bool(raw.get("allow_insecure_http"))
    if transport == "http":
        try:
            base_url = validate_base_url(
                str(raw.get("docker_url") or ""),
                allow_insecure_http=allow_insecure_http,
            )
        except AppError:
            base_url = ""

    return {
        "transport": transport if transport in TRANSPORTS else "http",
        "docker_url": base_url,
        "socket_path": str(raw.get("socket_path") or "") if transport == "unix" else "",
        "ssh_host": str(raw.get("ssh_host") or "") if transport == "ssh" else "",
        "ssh_port": _clamp(_as_int(raw.get("ssh_port"), 22), 1, 65535),
        "ssh_username": (
            str(raw.get("ssh_username") or "") if transport == "ssh" else ""
        ),
        "verify_tls": bool(raw.get("verify_tls", True)),
        "allow_insecure_http": allow_insecure_http,
        "allow_restart": bool(raw.get("allow_restart")),
        "log_lines": _clamp(
            _as_int(raw.get("log_lines"), DEFAULT_LOG_LINES),
            MIN_LOG_LINES,
            MAX_LOG_LINES,
        ),
        "configured": config is not None,
        "configuration_error": error,
    }


def _docker_error(response: httpx.Response) -> str:
    message = ""
    try:
        data = response.json()
        if isinstance(data, dict):
            message = str(data.get("message") or "")
    except ValueError:
        message = ""
    message = message.strip()[:MAX_TEXT]
    if message:
        return f"Docker API: {message}"
    return f"Docker API вернул HTTP {response.status_code}"


def _build_ssl_context(config: DockerConfig, temp_dir: str) -> ssl.SSLContext | bool:
    if config.base_url.startswith("http://"):
        return True
    if not config.verify_tls:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    try:
        if config.ca_cert:
            context = ssl.create_default_context(cadata=config.ca_cert)
        else:
            context = ssl.create_default_context()
    except (ssl.SSLError, ValueError) as exc:
        raise AppError(
            "DOCKER_TLS_INVALID",
            "Не удалось прочитать CA-сертификат Docker",
            422,
        ) from exc

    if config.client_cert and config.client_key:
        cert_path = Path(temp_dir) / "client.crt"
        key_path = Path(temp_dir) / "client.key"
        try:
            cert_path.write_text(config.client_cert, encoding="utf-8")
            key_path.write_text(config.client_key, encoding="utf-8")
            if os.name == "posix":
                cert_path.chmod(0o600)
                key_path.chmod(0o600)
            context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        except (OSError, ssl.SSLError) as exc:
            raise AppError(
                "DOCKER_TLS_INVALID",
                "Не удалось загрузить клиентский сертификат Docker",
                422,
            ) from exc
    return context


def _auth_headers(config: DockerConfig) -> dict[str, str]:
    if not config.api_token:
        return {}
    return {config.api_token_header: config.api_token_prefix + config.api_token}


@asynccontextmanager
async def _http_client(config: DockerConfig) -> AsyncIterator[httpx.AsyncClient]:
    headers = _auth_headers(config)

    if config.transport == "unix":
        transport = httpx.AsyncHTTPTransport(
            uds=config.socket_path,
            trust_env=False,
        )
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://docker",
            timeout=config.timeout,
            headers=headers,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            yield client
        return

    with tempfile.TemporaryDirectory(prefix="home-ai-docker-") as temp_dir:
        verify = _build_ssl_context(config, temp_dir)
        transport = httpx.AsyncHTTPTransport(verify=verify, trust_env=False)
        async with httpx.AsyncClient(
            transport=transport,
            base_url=config.base_url,
            timeout=config.timeout,
            headers=headers,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            yield client


def _epoch_iso(value: Any) -> str | None:
    try:
        timestamp = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    try:
        return datetime.fromtimestamp(timestamp, UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _format_ports(ports: Any) -> list[str]:
    if not isinstance(ports, list):
        return []
    result: list[str] = []
    for item in ports:
        if not isinstance(item, dict):
            continue
        private = item.get("PrivatePort")
        public = item.get("PublicPort")
        protocol = item.get("Type") or "tcp"
        ip = item.get("IP") or "0.0.0.0"
        if private is None:
            continue
        if public:
            result.append(f"{ip}:{public}->{private}/{protocol}")
        else:
            result.append(f"{private}/{protocol}")
    return result


def _labels_view(labels: Any) -> dict[str, str | None]:
    if not isinstance(labels, dict):
        return {"compose_project": None, "compose_service": None}
    return {
        "compose_project": labels.get("com.docker.compose.project"),
        "compose_service": labels.get("com.docker.compose.service"),
    }


def container_summary(item: dict[str, Any]) -> dict[str, Any]:
    """Нормализует элемент ответа /containers/json."""
    names = item.get("Names")
    if isinstance(names, list) and names:
        name = str(names[0]).lstrip("/")
    else:
        name = str(item.get("Id") or "")[:12]
    return {
        "id": item.get("Id"),
        "name": name,
        "image": item.get("Image"),
        "command": str(item.get("Command") or "")[:MAX_TEXT],
        "created": _epoch_iso(item.get("Created")),
        "state": str(item.get("State") or "").casefold(),
        "status": item.get("Status"),
        "ports": _format_ports(item.get("Ports")),
        **_labels_view(item.get("Labels")),
    }


def _command_view(config: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for key in ("Entrypoint", "Cmd"):
        value = config.get(key)
        if isinstance(value, list):
            result.extend(str(part)[:MAX_TEXT] for part in value[:50])
    return result


def _network_ports(value: Any) -> list[str]:
    if not isinstance(value, dict):
        return []
    result: list[str] = []
    for container_port, bindings in value.items():
        if not isinstance(bindings, list) or not bindings:
            result.append(str(container_port))
            continue
        for binding in bindings:
            if not isinstance(binding, dict):
                continue
            host_ip = binding.get("HostIp") or "0.0.0.0"
            host_port = binding.get("HostPort")
            if host_port:
                result.append(f"{host_ip}:{host_port}->{container_port}")
            else:
                result.append(str(container_port))
    return result


def _networks_view(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, dict):
        return []
    result: list[dict[str, Any]] = []
    for name, data in value.items():
        if not isinstance(data, dict):
            continue
        result.append(
            {
                "name": str(name),
                "ip_address": data.get("IPAddress"),
                "gateway": data.get("Gateway"),
                "mac_address": data.get("MacAddress"),
            }
        )
    return result[:20]


def _mounts_view(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for item in value[:50]:
        if not isinstance(item, dict):
            continue
        result.append(
            {
                "type": item.get("Type"),
                "source": item.get("Source"),
                "destination": item.get("Destination"),
                "read_only": bool(item.get("RW") is False),
            }
        )
    return result


def container_details(data: dict[str, Any]) -> dict[str, Any]:
    """Нормализует ответ /containers/{id}/json без Env и секретов."""
    state = data.get("State") if isinstance(data.get("State"), dict) else {}
    config = data.get("Config") if isinstance(data.get("Config"), dict) else {}
    host = data.get("HostConfig") if isinstance(data.get("HostConfig"), dict) else {}
    network = (
        data.get("NetworkSettings")
        if isinstance(data.get("NetworkSettings"), dict)
        else {}
    )
    health = state.get("Health") if isinstance(state.get("Health"), dict) else {}
    restart_policy = (
        host.get("RestartPolicy")
        if isinstance(host.get("RestartPolicy"), dict)
        else {}
    )
    return {
        "id": data.get("Id"),
        "name": str(data.get("Name") or "").lstrip("/"),
        "image": config.get("Image") or data.get("Image"),
        "created": data.get("Created"),
        "state": str(state.get("Status") or "").casefold(),
        "running": bool(state.get("Running")),
        "paused": bool(state.get("Paused")),
        "restarting": bool(state.get("Restarting")),
        "dead": bool(state.get("Dead")),
        "exit_code": state.get("ExitCode"),
        "error": str(state.get("Error") or "")[:MAX_TEXT],
        "started_at": state.get("StartedAt"),
        "finished_at": state.get("FinishedAt"),
        "health": health.get("Status"),
        "restart_policy": restart_policy.get("Name"),
        "network_mode": host.get("NetworkMode"),
        "command": _command_view(config),
        "ports": _network_ports(network.get("Ports")),
        "networks": _networks_view(network.get("Networks")),
        "mounts": _mounts_view(data.get("Mounts")),
    }


def decode_logs(data: bytes) -> str:
    """Декодирует логи Docker, включая мультиплексированный поток.

    Docker при ``Tty=false`` добавляет 8-байтовый заголовок к каждому
    кадру. Если заголовок не распознан, считаем поток обычным текстом:
    так работают контейнеры с TTY и SSH-транспорт.
    """
    if len(data) >= 8 and data[0] in (0, 1, 2) and data[1:4] == b"\x00\x00\x00":
        chunks: list[bytes] = []
        offset = 0
        while offset + 8 <= len(data):
            size = int.from_bytes(data[offset + 4 : offset + 8], "big")
            start = offset + 8
            end = start + size
            if size < 0 or end > len(data):
                chunks = []
                break
            chunks.append(data[start:end])
            offset = end
        if chunks:
            return b"".join(chunks).decode("utf-8", errors="replace")
    return data.decode("utf-8", errors="replace")


def truncate_logs(text: str) -> tuple[str, bool]:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= MAX_LOG_BYTES:
        return text, False
    tail = encoded[-MAX_LOG_BYTES:].decode("utf-8", errors="replace")
    return tail, True


def _ssh_container_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("ID"),
        "name": item.get("Names"),
        "image": item.get("Image"),
        "command": str(item.get("Command") or "")[:MAX_TEXT],
        "created": item.get("CreatedAt"),
        "state": str(item.get("State") or "").casefold(),
        "status": item.get("Status"),
        "ports": [
            part.strip()
            for part in str(item.get("Ports") or "").split(",")
            if part.strip()
        ],
        "compose_project": None,
        "compose_service": None,
    }


def info_view(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": data.get("Name"),
        "server_version": data.get("ServerVersion"),
        "operating_system": data.get("OperatingSystem"),
        "architecture": data.get("Architecture"),
        "driver": data.get("Driver"),
        "containers": _as_int(data.get("Containers"), 0),
        "containers_running": _as_int(data.get("ContainersRunning"), 0),
        "containers_paused": _as_int(data.get("ContainersPaused"), 0),
        "containers_stopped": _as_int(data.get("ContainersStopped"), 0),
        "images": _as_int(data.get("Images"), 0),
        "cpus": _as_int(data.get("NCPU"), 0),
        "memory_total": _as_int(data.get("MemTotal"), 0),
    }


class DockerClient:
    def __init__(
        self,
        config: DockerConfig,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._http_transport = http_transport

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[httpx.AsyncClient]:
        """Открывает HTTP-клиент; в тестах можно подменить transport."""
        if self._http_transport is not None:
            async with httpx.AsyncClient(
                transport=self._http_transport,
                base_url=self.config.base_url or "http://docker",
                timeout=self.config.timeout,
                headers=_auth_headers(self.config),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                yield client
            return
        async with _http_client(self.config) as client:
            yield client

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        try:
            async with self._client() as client:
                response = await client.request(method, path, params=params)
        except httpx.TimeoutException as exc:
            raise AppError(
                "DOCKER_TIMEOUT", "Docker API не ответил вовремя", 504
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(
                "DOCKER_UNAVAILABLE",
                "Не удалось подключиться к Docker API. Проверьте адрес, "
                "транспорт и доступность прокси.",
                502,
            ) from exc

        if response.status_code in (401, 403):
            raise AppError(
                "DOCKER_AUTH",
                "Docker API отклонил авторизацию",
                502,
            )
        if response.status_code == 404:
            raise AppError(
                "DOCKER_NOT_FOUND",
                "Контейнер или ресурс Docker не найден",
                404,
            )
        if response.status_code >= 400:
            raise AppError("DOCKER_API_ERROR", _docker_error(response), 502)
        return response

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> Any:
        response = await self._request(method, path, params=params)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise AppError(
                "DOCKER_INVALID_RESPONSE", "Docker API вернул не JSON", 502
            ) from exc

    async def _ssh_run(self, command: str, *, combine_stderr: bool = False) -> str:
        try:
            import asyncssh
        except ImportError as exc:  # pragma: no cover - зависимость в requirements
            raise AppError(
                "DOCKER_SSH_UNAVAILABLE",
                "Для SSH-транспорта не установлен asyncssh",
                500,
            ) from exc

        if not self.config.ssh_known_hosts:
            raise AppError(
                "DOCKER_SSH_KNOWN_HOSTS_REQUIRED",
                "Для SSH обязательно заполните known_hosts",
                422,
            )
        try:
            known_hosts = asyncssh.import_known_hosts(self.config.ssh_known_hosts)
        except Exception as exc:
            raise AppError(
                "DOCKER_SSH_KNOWN_HOSTS",
                "Не удалось прочитать known_hosts",
                422,
            ) from exc

        client_keys = None
        if self.config.ssh_key:
            try:
                client_keys = [
                    asyncssh.import_private_key(
                        self.config.ssh_key,
                        passphrase=self.config.ssh_key_passphrase,
                    )
                ]
            except Exception as exc:
                raise AppError(
                    "DOCKER_SSH_KEY",
                    "Не удалось прочитать SSH-ключ",
                    422,
                ) from exc

        try:
            async with asyncssh.connect(
                self.config.ssh_host,
                port=self.config.ssh_port,
                username=self.config.ssh_username,
                password=self.config.ssh_password or None,
                client_keys=client_keys,
                known_hosts=known_hosts,
                connect_timeout=self.config.timeout,
                login_timeout=self.config.timeout,
            ) as connection:
                result = await connection.run(
                    command,
                    check=False,
                    timeout=self.config.timeout,
                )
        except TimeoutError as exc:
            raise AppError(
                "DOCKER_SSH_TIMEOUT", "SSH-команда Docker не ответила вовремя", 504
            ) from exc
        except OSError as exc:
            raise AppError(
                "DOCKER_SSH_UNAVAILABLE",
                "Не удалось подключиться по SSH. Проверьте хост, порт и ключи.",
                502,
            ) from exc
        except Exception as exc:
            # asyncssh.Error и ошибки аутентификации.
            raise AppError(
                "DOCKER_SSH_ERROR",
                f"Ошибка SSH-подключения: {str(exc)[:MAX_TEXT]}",
                502,
            ) from exc

        if result.exit_status != 0:
            stderr = str(result.stderr or "").strip()[:MAX_TEXT]
            raise AppError(
                "DOCKER_SSH_COMMAND",
                "Команда Docker завершилась с ошибкой"
                + (f": {stderr}" if stderr else ""),
                502,
            )
        output = str(result.stdout or "")
        if combine_stderr:
            output += str(result.stderr or "")
        return output

    async def _ssh_json(self, command: str) -> Any:
        output = await self._ssh_run(command)
        if not output.strip():
            return None
        try:
            return json.loads(output)
        except ValueError as exc:
            raise AppError(
                "DOCKER_INVALID_RESPONSE", "Docker вернул некорректный JSON", 502
            ) from exc

    async def info(self) -> dict[str, Any]:
        if self.config.transport == "ssh":
            data = await self._ssh_json("docker info --format '{{json .}}'")
        else:
            data = await self._request_json("GET", "/info")
        return info_view(data if isinstance(data, dict) else {})

    async def containers(self) -> list[dict[str, Any]]:
        if self.config.transport == "ssh":
            output = await self._ssh_run(
                "docker ps -a --no-trunc --format '{{json .}}'"
            )
            items: list[dict[str, Any]] = []
            for line in output.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    items.append(_ssh_container_summary(item))
        else:
            data = await self._request_json(
                "GET", "/containers/json", params={"all": "1"}
            )
            items = [
                container_summary(item)
                for item in (data if isinstance(data, list) else [])
                if isinstance(item, dict)
            ]
        items.sort(
            key=lambda item: (
                str(item.get("state") or "") != "running",
                str(item.get("name") or "").casefold(),
            )
        )
        return items[:MAX_CONTAINERS]

    async def container(self, ref: str) -> dict[str, Any]:
        ref = validate_container_ref(ref)
        if self.config.transport == "ssh":
            data = await self._ssh_json(f"docker inspect {shlex.quote(ref)}")
            if isinstance(data, list) and data:
                data = data[0]
        else:
            data = await self._request_json("GET", f"/containers/{ref}/json")
        if not isinstance(data, dict):
            raise AppError(
                "DOCKER_NOT_FOUND", "Контейнер не найден", 404
            )
        return container_details(data)

    async def logs(self, ref: str, tail: int | None = None) -> tuple[str, bool]:
        ref = validate_container_ref(ref)
        lines = _clamp(
            _as_int(tail, self.config.log_lines) if tail is not None else self.config.log_lines,
            MIN_LOG_LINES,
            MAX_LOG_LINES,
        )
        if self.config.transport == "ssh":
            text = await self._ssh_run(
                f"docker logs --tail {lines} {shlex.quote(ref)}",
                combine_stderr=True,
            )
        else:
            response = await self._request(
                "GET",
                f"/containers/{ref}/logs",
                params={
                    "stdout": "1",
                    "stderr": "1",
                    "tail": str(lines),
                    "timestamps": "0",
                },
            )
            text = decode_logs(response.content)
        return truncate_logs(text)

    async def restart(self, ref: str) -> None:
        ref = validate_container_ref(ref)
        if self.config.transport == "ssh":
            await self._ssh_run(f"docker restart {shlex.quote(ref)}")
            return
        await self._request(
            "POST",
            f"/containers/{ref}/restart",
            params={"t": "10"},
        )


__all__ = [
    "CONTAINER_REF_RE",
    "DockerClient",
    "DockerConfig",
    "build_config",
    "container_details",
    "container_summary",
    "decode_logs",
    "describe_config",
    "info_view",
    "load_config",
    "truncate_logs",
    "validate_base_url",
    "validate_container_ref",
]
