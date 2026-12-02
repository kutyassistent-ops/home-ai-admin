"""Сетевые проверки HTTP, TCP и ICMP.

Все проверки асинхронные и ограничены таймаутом. Внешние команды
запускаются только через exec-список, без shell, а адрес перед этим
проходит строгую валидацию в schemas.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import re
import ssl
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography import x509

from .schemas import parse_expected_status, validate_host, validate_http_url

MAX_ERROR_LENGTH = 1000
RTT_RE = re.compile(
    r"(?:time|время|temps|zeit)[=<]\s*([0-9]+(?:[.,][0-9]+)?)\s*(?:ms|мс)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CheckResult:
    """Результат одной проверки."""

    status: str
    latency_ms: int | None = None
    status_code: int | None = None
    error: str | None = None
    warning_codes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    tls_expires_at: str | None = None
    tls_days_remaining: int | None = None


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


def _clean_error(value: str) -> str:
    return " ".join(value.split())[:MAX_ERROR_LENGTH]


def _parse_rtt_ms(output: str) -> int | None:
    match = RTT_RE.search(output)
    if match is None:
        return None
    try:
        return max(0, int(float(match.group(1).replace(",", "."))))
    except ValueError:
        return None


async def check_http(target: Mapping[str, Any], *, timeout: float) -> CheckResult:
    url = validate_http_url(str(target.get("target", "")))
    method = str(target.get("method") or "GET").upper()
    if method not in ("GET", "HEAD"):
        method = "GET"
    low, high = parse_expected_status(
        str(target.get("expected_status") or "200-399")
    )
    verify_tls = bool(target.get("verify_tls", True))
    started = time.monotonic()

    try:
        # asyncio.timeout ограничивает проверку целиком: read-timeout httpx
        # действует на каждое чтение, поэтому медленный сервер мог бы
        # присылать заголовки бесконечно и занимать слот планировщика.
        # stream не читает тело ответа: проверяем доступность и код,
        # а не скачиваем произвольный объём данных.
        async with (
            asyncio.timeout(timeout),
            httpx.AsyncClient(
                timeout=timeout,
                verify=verify_tls,
                follow_redirects=False,
                trust_env=False,
                headers={"User-Agent": "HomeAIAdmin-Uptime/0.1"},
            ) as client,
            client.stream(method, url) as response,
        ):
            status_code = response.status_code
    except (TimeoutError, httpx.TimeoutException):
        return CheckResult(
            "down",
            _elapsed_ms(started),
            error=f"Таймаут HTTP-запроса ({timeout:g} с)",
        )
    except Exception as exc:
        return CheckResult(
            "down",
            _elapsed_ms(started),
            error=_clean_error(f"{type(exc).__name__}: {exc}"),
        )

    latency = _elapsed_ms(started)
    if low <= status_code <= high:
        return CheckResult("up", latency, status_code=status_code)
    return CheckResult(
        "down",
        latency,
        status_code=status_code,
        error=f"HTTP {status_code}, ожидался статус {low}-{high}",
    )


async def check_tcp(target: Mapping[str, Any], *, timeout: float) -> CheckResult:
    host = validate_host(str(target.get("target", "")))
    try:
        port = int(target.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        return CheckResult("down", None, error="Некорректный TCP-порт")

    started = time.monotonic()
    writer: asyncio.StreamWriter | None = None
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except TimeoutError:
        return CheckResult(
            "down",
            _elapsed_ms(started),
            error=f"Таймаут TCP-подключения ({timeout:g} с)",
        )
    except Exception as exc:
        return CheckResult(
            "down",
            _elapsed_ms(started),
            error=_clean_error(f"{type(exc).__name__}: {exc}"),
        )
    finally:
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    return CheckResult("up", _elapsed_ms(started))


async def check_ping(target: Mapping[str, Any], *, timeout: float) -> CheckResult:
    host = validate_host(str(target.get("target", "")))
    if sys.platform == "win32":
        args = ["ping", "-n", "1", "-w", str(max(1, int(timeout * 1000))), host]
        kwargs: dict[str, Any] = {
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)
        }
    else:
        args = ["ping", "-c", "1", host]
        kwargs = {}

    started = time.monotonic()
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **kwargs,
        )
    except FileNotFoundError:
        return CheckResult(
            "down", None, error="Команда ping не найдена в системе"
        )
    except Exception as exc:
        return CheckResult(
            "down", None, error=_clean_error(f"{type(exc).__name__}: {exc}")
        )

    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=timeout
        )
    except TimeoutError:
        process.kill()
        with contextlib.suppress(Exception):
            await process.wait()
        return CheckResult(
            "down",
            _elapsed_ms(started),
            error=f"Таймаут ping ({timeout:g} с)",
        )

    latency = _elapsed_ms(started)
    output = stdout.decode("utf-8", errors="replace")
    errors = stderr.decode("utf-8", errors="replace")
    if process.returncode == 0:
        rtt = _parse_rtt_ms(output)
        return CheckResult("up", rtt if rtt is not None else latency)

    message = errors.strip() or output.strip() or (
        f"ping завершился с кодом {process.returncode}"
    )
    return CheckResult("down", latency, error=_clean_error(message))


async def inspect_tls_certificate(
    host: str, port: int, *, timeout: float
) -> tuple[str, int] | None:
    """Считывает срок действия сертификата, не проверяя цепочку доверия.

    Проверка доверия остаётся за основным HTTPS-запросом (`verify_tls`).
    Отдельный handshake нужен, чтобы предупреждать о сроке действия и для
    целей, где владелец осознанно выключил проверку самоподписанного TLS.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    writer: asyncio.StreamWriter | None = None
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(
                host,
                port,
                ssl=context,
                server_hostname=host,
            ),
            timeout=timeout,
        )
        ssl_object = writer.get_extra_info("ssl_object")
        certificate_der = (
            ssl_object.getpeercert(binary_form=True) if ssl_object else None
        )
        if not certificate_der:
            return None
        certificate = x509.load_der_x509_certificate(certificate_der)
        expires_at = getattr(certificate, "not_valid_after_utc", None)
        if expires_at is None:
            expires_at = certificate.not_valid_after.replace(tzinfo=UTC)
        expires_at = expires_at.astimezone(UTC)
        days_remaining = math.floor(
            (expires_at - datetime.now(UTC)).total_seconds() / 86400
        )
        return expires_at.isoformat(), days_remaining
    except Exception:
        return None
    finally:
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


def _with_latency_warning(
    result: CheckResult, target: Mapping[str, Any]
) -> CheckResult:
    if result.status != "up" or result.latency_ms is None:
        return result
    try:
        threshold = int(target.get("latency_warning_ms") or 0)
    except (TypeError, ValueError):
        threshold = 0
    if threshold <= 0 or result.latency_ms <= threshold:
        return result
    return CheckResult(
        status=result.status,
        latency_ms=result.latency_ms,
        status_code=result.status_code,
        error=result.error,
        warning_codes=(*result.warning_codes, "latency_high"),
        warnings=(
            *result.warnings,
            f"Задержка {result.latency_ms} мс выше порога {threshold} мс.",
        ),
        tls_expires_at=result.tls_expires_at,
        tls_days_remaining=result.tls_days_remaining,
    )


async def run_check(
    target: Mapping[str, Any], *, allow_ping: bool = True
) -> CheckResult:
    """Выполняет проверку по типу цели, не выпуская исключения наружу."""
    kind = str(target.get("kind") or "")
    try:
        timeout = float(target.get("timeout_seconds") or 10)
    except (TypeError, ValueError):
        timeout = 10.0
    timeout = min(60.0, max(1.0, timeout))

    try:
        if kind == "http":
            validated_url = validate_http_url(str(target.get("target") or ""))
            parsed = urlsplit(validated_url)
            tls_warning_days = 0
            if parsed.scheme.lower() == "https":
                try:
                    tls_warning_days = int(target.get("tls_warning_days", 30))
                except (TypeError, ValueError):
                    tls_warning_days = 30
            if parsed.scheme.lower() == "https" and tls_warning_days > 0:
                http_result, certificate = await asyncio.gather(
                    check_http(target, timeout=timeout),
                    inspect_tls_certificate(
                        parsed.hostname or "",
                        parsed.port or 443,
                        timeout=timeout,
                    ),
                )
                codes = list(http_result.warning_codes)
                messages = list(http_result.warnings)
                expiry = None
                days_remaining = None
                if certificate is None:
                    codes.append("tls_probe_failed")
                    messages.append(
                        "Не удалось получить срок действия TLS-сертификата."
                    )
                else:
                    expiry, days_remaining = certificate
                    if days_remaining <= tls_warning_days:
                        codes.append("tls_expiring")
                        if days_remaining < 0:
                            messages.append(
                                "TLS-сертификат просрочен на "
                                f"{abs(days_remaining)} дн."
                            )
                        else:
                            messages.append(
                                "TLS-сертификат истекает через "
                                f"{days_remaining} дн."
                            )
                http_result = CheckResult(
                    status=http_result.status,
                    latency_ms=http_result.latency_ms,
                    status_code=http_result.status_code,
                    error=http_result.error,
                    warning_codes=tuple(dict.fromkeys(codes)),
                    warnings=tuple(messages),
                    tls_expires_at=expiry,
                    tls_days_remaining=days_remaining,
                )
            else:
                http_result = await check_http(target, timeout=timeout)
            return _with_latency_warning(http_result, target)
        if kind == "tcp":
            return _with_latency_warning(
                await check_tcp(target, timeout=timeout), target
            )
        if kind == "ping":
            if not allow_ping:
                return CheckResult(
                    "down",
                    None,
                    error="ICMP-проверки отключены в настройках модуля",
                )
            return _with_latency_warning(
                await check_ping(target, timeout=timeout), target
            )
        return CheckResult(
            "down", None, error=f"Неизвестный тип проверки: {kind!r}"
        )
    except Exception as exc:
        return CheckResult(
            "down", None, error=_clean_error(f"{type(exc).__name__}: {exc}")
        )


__all__ = [
    "CheckResult",
    "check_http",
    "check_ping",
    "check_tcp",
    "inspect_tls_certificate",
    "run_check",
]
