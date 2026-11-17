"""Выполнение команд на хостах SSH и WinRM.

Безопасность:
- команда обязана полностью совпасть с включённым шаблоном whitelist;
- уровень доступа хоста и шаблона объединяются по строгому правилу;
- для SSH отпечаток ключа сервера закрепляется администратором;
- сетевые адаптеры загружаются лениво, чтобы ошибка зависимости не
  роняла загрузку всего модуля;
- вывод ограничивается по размеру до сохранения в БД и ответ API.
"""

from __future__ import annotations

import asyncio
import hmac
import importlib
import logging
import re
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import secrets as secrets_service
from backend.core.errors import AppError, forbidden
from backend.core.models import CommandWhitelist, Host
from backend.core.secrets import SecretsError

from .models import validate_command

logger = logging.getLogger(__name__)

LEVEL_RANK = {"read_only": 0, "confirm": 1, "danger": 2}
MAX_OUTPUT_BYTES = 64 * 1024
MAX_TIMEOUT_SECONDS = 300


@dataclass(frozen=True)
class ExecutionPlan:
    command: str
    whitelist_id: int
    whitelist_pattern: str
    whitelist_access_level: str
    access_level: str

    @property
    def requires_confirmation(self) -> bool:
        return self.access_level != "read_only"


@dataclass(frozen=True)
class CommandOutput:
    stdout: str
    stderr: str
    exit_status: int | None
    truncated: bool
    duration_ms: int


def access_rank(level: str) -> int:
    try:
        return LEVEL_RANK[level]
    except KeyError as exc:
        raise ValueError(f"Неизвестный уровень доступа: {level!r}") from exc


def resolve_access_level(host_level: str, whitelist_level: str) -> str:
    """Объединяет уровень хоста и шаблона.

    - read_only-хост допускает только read_only-команды;
    - danger-хост требует подтверждения даже для чтения;
    - в остальных случаях действует уровень шаблона.
    """
    host_rank = access_rank(host_level)
    command_rank = access_rank(whitelist_level)
    if host_rank == 0 and command_rank > 0:
        raise forbidden("Хост помечен как read_only: изменение запрещено")
    if host_rank == 2:
        return "danger"
    if command_rank == 0:
        return "read_only"
    return whitelist_level


def match_whitelist(
    entries: list[CommandWhitelist], command: str
) -> CommandWhitelist | None:
    """Возвращает самый строгий шаблон, полностью совпавший с командой."""
    best: CommandWhitelist | None = None
    for entry in entries:
        if not entry.enabled:
            continue
        try:
            matched = re.fullmatch(entry.pattern, command) is not None
        except re.error:
            logger.warning("Пропущен некорректный шаблон whitelist #%s", entry.id)
            continue
        if not matched:
            continue
        if best is None or access_rank(entry.access_level) > access_rank(
            best.access_level
        ):
            best = entry
    return best


async def find_whitelist_entry(
    session: AsyncSession, host: Host, command: str
) -> CommandWhitelist | None:
    """Ищет шаблон для хоста: общий или привязанный к нему.

    Шаблоны других модулей не применяются: выполнение команд относится
    только к модулю hosts.
    """
    rows = list(
        (
            await session.execute(
                select(CommandWhitelist).where(
                    CommandWhitelist.enabled.is_(True),
                    or_(
                        CommandWhitelist.module_id.is_(None),
                        CommandWhitelist.module_id == "hosts",
                    ),
                    or_(
                        CommandWhitelist.host_id.is_(None),
                        CommandWhitelist.host_id == host.id,
                    ),
                )
            )
        ).scalars()
    )
    return match_whitelist(rows, command)


async def plan_execution(
    session: AsyncSession, host: Host, command: str
) -> ExecutionPlan:
    """Проверяет команду до создания подтверждения или выполнения."""
    if host.kind not in ("ssh", "winrm"):
        raise AppError(
            "HOST_KIND_UNSUPPORTED",
            "Выполнение команд поддерживается только для SSH и WinRM",
            422,
        )
    if not host.enabled:
        raise AppError("HOST_DISABLED", "Хост отключён", 409)
    if not host.username:
        raise AppError("HOST_USERNAME_MISSING", "У хоста не задан пользователь", 409)

    try:
        command = validate_command(command)
    except ValueError as exc:
        raise AppError("INVALID_COMMAND", str(exc), 422) from exc

    entry = await find_whitelist_entry(session, host, command)
    if entry is None:
        raise forbidden("Команда не разрешена белым списком")

    if host.kind == "ssh":
        options = host.options_json or {}
        if not options.get("ssh_fingerprint"):
            raise AppError(
                "SSH_HOST_KEY_NOT_TRUSTED",
                "Сначала проверьте и закрепите SSH-ключ хоста",
                409,
            )

    return ExecutionPlan(
        command=command,
        whitelist_id=entry.id,
        whitelist_pattern=entry.pattern,
        whitelist_access_level=entry.access_level,
        access_level=resolve_access_level(host.access_level, entry.access_level),
    )


async def get_host_credential(session: AsyncSession, host: Host) -> str:
    if not host.secret_id:
        raise AppError(
            "HOST_CREDENTIAL_MISSING",
            "Для хоста не заданы учётные данные",
            409,
        )
    try:
        value = await secrets_service.get_secret_value(session, host.secret_id)
    except SecretsError as exc:
        raise AppError(
            "HOST_CREDENTIAL_UNAVAILABLE",
            "Не удалось расшифровать учётные данные хоста",
            500,
        ) from exc
    if value is None:
        raise AppError(
            "HOST_CREDENTIAL_MISSING",
            "Для хоста не заданы учётные данные",
            409,
        )
    return value


def _auth_method(host: Host) -> str:
    method = str((host.options_json or {}).get("auth_method") or "password")
    if method not in ("password", "key"):
        raise AppError("HOST_AUTH_INVALID", "Неизвестный способ аутентификации", 422)
    if host.kind == "winrm" and method != "password":
        raise AppError(
            "HOST_AUTH_INVALID",
            "WinRM поддерживает только аутентификацию по паролю",
            422,
        )
    return method


def _safe_error(exc: Exception) -> str:
    """Не даём секретам и трассировкам попасть в аудит и ответ."""
    return f"{type(exc).__name__}: {exc}"[:300]


def _truncate_output(value: str | bytes | None) -> tuple[str, bool]:
    if value is None:
        return "", False
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= MAX_OUTPUT_BYTES:
        return value, False
    cut = encoded[:MAX_OUTPUT_BYTES].decode("utf-8", errors="ignore")
    return cut + "\n… вывод обрезан", True


def _import_asyncssh():
    try:
        return importlib.import_module("asyncssh")
    except ImportError as exc:
        raise AppError(
            "SSH_UNAVAILABLE",
            "Не установлен пакет asyncssh",
            500,
        ) from exc


def validate_ssh_private_key(value: str) -> None:
    """Проверяет ключ при сохранении, чтобы ошибка не всплыла позже."""
    asyncssh = _import_asyncssh()
    try:
        asyncssh.import_private_key(value)
    except Exception as exc:
        raise AppError(
            "SSH_INVALID_KEY",
            "Не удалось разобрать закрытый ключ SSH. "
            "Ключ с парольной фразой не поддерживается.",
            422,
        ) from exc


async def _connect_ssh(
    host: Host,
    *,
    username: str,
    credential: str,
    auth_method: str,
    timeout: int,
    pinned_fingerprint: str | None,
):
    asyncssh = _import_asyncssh()
    observed: dict[str, str] = {}

    class _PinnedHostKeyClient(asyncssh.SSHClient):
        """Проверяет ключ сервера до отправки пароля или ключа клиента."""

        def validate_host_public_key(self, hostname, addr, port, key) -> bool:
            fingerprint = key.get_fingerprint()
            observed["fingerprint"] = fingerprint
            if pinned_fingerprint is None:
                # Режим проверки: администратор ещё не закрепил отпечаток.
                return True
            return hmac.compare_digest(fingerprint, pinned_fingerprint)

    options: dict[str, Any] = {
        "host": host.address,
        "port": host.port or 22,
        "username": username,
        # Пустой набор не даёт asyncssh использовать файл known_hosts,
        # но включает callback проверки ключа. known_hosts=None полностью
        # отключил бы проверку и позволил отправить учётные данные
        # серверу с подменённым ключом.
        "known_hosts": ((), (), ()),
        "client_factory": _PinnedHostKeyClient,
        "connect_timeout": min(timeout, 15),
        "login_timeout": min(timeout, 15),
        # Не читаем ~/.ssh/config и не используем ssh-agent: параметры
        # подключения задаёт только приложение.
        "config": None,
        "agent_path": None,
        "kbdint_auth": False,
        "host_based_auth": False,
        "disable_trivial_auth": True,
    }
    if auth_method == "key":
        try:
            options["client_keys"] = [asyncssh.import_private_key(credential)]
        except Exception as exc:
            raise AppError(
                "SSH_INVALID_KEY",
                "Не удалось разобрать закрытый ключ SSH",
                422,
            ) from exc
        options["preferred_auth"] = ["publickey"]
        options["public_key_auth"] = True
        options["password_auth"] = False
    else:
        options["password"] = credential
        # client_keys=None отключает загрузку ключей по умолчанию и агента.
        options["client_keys"] = None
        options["preferred_auth"] = ["password"]
        options["public_key_auth"] = False
        options["password_auth"] = True

    try:
        return await asyncssh.connect(**options)
    except Exception as exc:
        observed_fingerprint = observed.get("fingerprint")
        if (
            pinned_fingerprint is not None
            and observed_fingerprint is not None
            and not hmac.compare_digest(observed_fingerprint, pinned_fingerprint)
        ) or isinstance(exc, asyncssh.HostKeyNotVerifiable):
            raise AppError(
                "SSH_HOST_KEY_MISMATCH",
                "Отпечаток SSH-ключа сервера не совпадает с закреплённым",
                409,
            ) from exc
        raise AppError(
            "SSH_CONNECTION_FAILED",
            f"Не удалось подключиться по SSH: {_safe_error(exc)}",
            502,
        ) from exc


def _server_fingerprint(conn) -> str:
    key = conn.get_server_host_key()
    if key is None:
        raise AppError(
            "SSH_HOST_KEY_MISSING",
            "Сервер не предъявил ключ",
            502,
        )
    return key.get_fingerprint()


async def _close_ssh(conn) -> None:
    with suppress(Exception):
        conn.close()
        await conn.wait_closed()


async def _run_ssh(
    host: Host,
    *,
    username: str,
    credential: str,
    auth_method: str,
    fingerprint: str,
    command: str,
    timeout: int,
) -> tuple[str, str, int | None, bool]:
    if not fingerprint:
        raise AppError(
            "SSH_HOST_KEY_NOT_TRUSTED",
            "Сначала проверьте и закрепите SSH-ключ хоста",
            409,
        )
    conn = await _connect_ssh(
        host,
        username=username,
        credential=credential,
        auth_method=auth_method,
        timeout=timeout,
        pinned_fingerprint=fingerprint,
    )
    try:
        actual = _server_fingerprint(conn)
        if not hmac.compare_digest(actual, fingerprint):
            raise AppError(
                "SSH_HOST_KEY_MISMATCH",
                "Отпечаток SSH-ключа сервера не совпадает с закреплённым",
                409,
            )
        try:
            result = await asyncio.wait_for(
                conn.run(command, check=False),
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise AppError(
                "SSH_TIMEOUT",
                f"Команда не завершилась за {timeout} с",
                504,
            ) from exc
        except Exception as exc:
            raise AppError(
                "SSH_COMMAND_FAILED",
                f"Ошибка выполнения команды: {_safe_error(exc)}",
                502,
            ) from exc

        stdout, truncated_out = _truncate_output(result.stdout)
        stderr, truncated_err = _truncate_output(result.stderr)
        return stdout, stderr, result.exit_status, truncated_out or truncated_err
    finally:
        await _close_ssh(conn)


async def probe_ssh_host_key(host: Host, *, timeout: int = 15) -> str:
    """Получает отпечаток ключа сервера без аутентификации.

    Callback возвращает False, поэтому asyncssh прерывает обмен ключами
    сразу после получения ключа сервера. Пароль или закрытый ключ клиента
    на этом этапе ещё не отправляются даже при MITM.
    """
    asyncssh = _import_asyncssh()
    observed: dict[str, str] = {}

    class _CaptureHostKeyClient(asyncssh.SSHClient):
        def validate_host_public_key(self, hostname, addr, port, key) -> bool:
            observed["fingerprint"] = key.get_fingerprint()
            return False

    try:
        conn = await asyncssh.connect(
            host=host.address,
            port=host.port or 22,
            username="host-key-probe",
            known_hosts=((), (), ()),
            client_factory=_CaptureHostKeyClient,
            connect_timeout=min(timeout, 15),
            login_timeout=min(timeout, 15),
            config=None,
            client_keys=None,
            agent_path=None,
        )
    except asyncssh.HostKeyNotVerifiable:
        # Ожидаемое завершение: ключ уже записан в observed.
        pass
    except Exception as exc:
        raise AppError(
            "SSH_PROBE_FAILED",
            f"Не удалось получить SSH-ключ: {_safe_error(exc)}",
            502,
        ) from exc
    else:
        # Защита на случай изменения поведения asyncssh.
        await _close_ssh(conn)

    fingerprint = observed.get("fingerprint")
    if not fingerprint:
        raise AppError(
            "SSH_HOST_KEY_MISSING",
            "Сервер не предъявил ключ",
            502,
        )
    return fingerprint


def _winrm_scheme(host: Host) -> str:
    """WinRM по умолчанию только HTTPS.

    HTTP допускается лишь при явной настройке winrm_scheme=http:
    NTLM по HTTP раскрывает учётные данные для перехвата/ретрансляции.
    """
    configured = str((host.options_json or {}).get("winrm_scheme") or "").lower()
    if configured == "http":
        return "http"
    return "https"


def _run_winrm_sync(
    host: Host,
    *,
    username: str,
    credential: str,
    command: str,
    timeout: int,
) -> tuple[str, str, int, bool]:
    try:
        winrm = importlib.import_module("winrm")
    except ImportError as exc:
        raise AppError(
            "WINRM_UNAVAILABLE",
            "Не установлен пакет pywinrm",
            500,
        ) from exc

    scheme = _winrm_scheme(host)
    port = host.port or (5986 if scheme == "https" else 5985)
    url = f"{scheme}://{host.address}:{port}/wsman"
    try:
        session = winrm.Session(
            url,
            auth=(username, credential),
            transport="ntlm",
            server_cert_validation="validate" if host.verify_tls else "ignore",
            operation_timeout_sec=timeout,
            read_timeout_sec=timeout + 5,
        )
        result = session.run_ps(command)
    except Exception as exc:
        raise AppError(
            "WINRM_CONNECTION_FAILED",
            f"Ошибка WinRM: {_safe_error(exc)}",
            502,
        ) from exc

    stdout, truncated_out = _truncate_output(result.std_out)
    stderr, truncated_err = _truncate_output(result.std_err)
    return stdout, stderr, int(result.status_code), truncated_out or truncated_err


async def _run_winrm(
    host: Host,
    *,
    username: str,
    credential: str,
    command: str,
    timeout: int,
) -> tuple[str, str, int | None, bool]:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                _run_winrm_sync,
                host,
                username=username,
                credential=credential,
                command=command,
                timeout=timeout,
            ),
            timeout=timeout + 15,
        )
    except TimeoutError as exc:
        raise AppError(
            "WINRM_TIMEOUT",
            f"Команда не завершилась за {timeout} с",
            504,
        ) from exc


async def execute_host_command(
    session: AsyncSession,
    host: Host,
    command: str,
    timeout_seconds: int,
) -> CommandOutput:
    """Выполняет уже разрешённую команду и возвращает безопасный результат."""
    if not 1 <= int(timeout_seconds) <= MAX_TIMEOUT_SECONDS:
        raise AppError("INVALID_TIMEOUT", "Недопустимый таймаут команды", 422)
    if not host.username:
        raise AppError("HOST_USERNAME_MISSING", "У хоста не задан пользователь", 409)

    credential = await get_host_credential(session, host)
    method = _auth_method(host)
    started = time.monotonic()

    if host.kind == "ssh":
        fingerprint = str((host.options_json or {}).get("ssh_fingerprint") or "")
        stdout, stderr, status, truncated = await _run_ssh(
            host,
            username=host.username,
            credential=credential,
            auth_method=method,
            fingerprint=fingerprint,
            command=command,
            timeout=timeout_seconds,
        )
    elif host.kind == "winrm":
        stdout, stderr, status, truncated = await _run_winrm(
            host,
            username=host.username,
            credential=credential,
            command=command,
            timeout=timeout_seconds,
        )
    else:
        raise AppError(
            "HOST_KIND_UNSUPPORTED",
            "Выполнение команд поддерживается только для SSH и WinRM",
            422,
        )

    return CommandOutput(
        stdout=stdout,
        stderr=stderr,
        exit_status=status,
        truncated=truncated,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


__all__ = [
    "CommandOutput",
    "ExecutionPlan",
    "access_rank",
    "execute_host_command",
    "find_whitelist_entry",
    "get_host_credential",
    "match_whitelist",
    "plan_execution",
    "probe_ssh_host_key",
    "resolve_access_level",
    "validate_ssh_private_key",
]
