import base64
import ipaddress
import math
import socket
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx2


@dataclass(frozen=True)
class Provider:
    provider: str
    model: str
    endpoint: str = ""
    enabled: bool = True
    paused: bool = False
    secret: str | None = field(default=None, repr=False)


@dataclass
class Result:
    reply: dict
    provider: str
    model: str | None
    attempts: list[dict]


class ProviderFailure(Exception):
    def __init__(self, attempts):
        super().__init__("No AI provider succeeded")
        self.attempts = attempts
        self.completed_calls: list[dict] = []


def _local_url(endpoint):
    url = urlsplit(endpoint)
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
        raise ValueError("Invalid OneJev endpoint")
    if url.query or url.fragment:
        raise ValueError("Invalid OneJev endpoint")
    if url.path != "/v1/systemone":
        raise ValueError("OneJev endpoint must end with /v1/systemone")
    port = url.port
    if url.hostname != "localhost":
        try:
            addresses = [ipaddress.ip_address(url.hostname)]
        except ValueError:
            addresses = [
                ipaddress.ip_address(a[4][0])
                for a in socket.getaddrinfo(url.hostname, port or 80, type=socket.SOCK_STREAM)
            ]
        if not addresses or any(not (a.is_private or a.is_loopback) for a in addresses):
            raise ValueError("OneJev endpoint must be local or LAN")
    return endpoint


def _validate(reply, questions):
    if not isinstance(reply, dict) or not isinstance(reply.get("answers"), dict):
        raise ValueError("Invalid AI response")
    if "model" in reply and (not isinstance(reply["model"], str) or not reply["model"].strip()):
        raise ValueError("Invalid AI model")
    for name, question in questions.items():
        answer = reply["answers"].get(name)
        if not isinstance(answer, dict):
            raise ValueError("Missing AI answer")
        kind = question["type"]
        if kind == "choice":
            probabilities = answer.get("probabilities")
            choice = answer.get("choice")
            if (
                not isinstance(probabilities, dict)
                or set(probabilities) != set(question["criteria"])
                or not isinstance(choice, str)
                or choice not in question["criteria"]
            ):
                raise ValueError("Invalid AI choice")
            values = probabilities.values()
        elif kind in {"noul", "score"}:
            values = [answer.get(kind)]
        else:
            raise ValueError("Unsupported question type")
        upper = len(question["criteria"]) - 1 if kind == "score" else 1
        if any(
            type(value) not in (float, int) or not 0 <= value <= upper or not math.isfinite(value)
            for value in values
        ):
            raise ValueError("Invalid AI answer")


def _delay(value, now):
    try:
        delay = float(value)
    except (TypeError, ValueError):
        try:
            delay = (parsedate_to_datetime(value) - now).total_seconds()
        except (TypeError, ValueError, OverflowError):
            delay = 1
    return max(0, delay) if math.isfinite(delay) else 1


def _usage(reply):
    usage = reply.get("usage")
    if not isinstance(usage, dict):
        return None
    return {
        name: value
        for name in ("input_tokens", "output_tokens")
        if type(value := usage.get(name)) is int and value >= 0
    }


def ask(providers, state, questions, *, images=(), client=None, retries=2, timeout=60):
    attempts = []
    own_client = client is None
    client = client or httpx2.Client(timeout=timeout, follow_redirects=False)
    try:
        for provider in providers:
            if not provider.enabled or provider.paused:
                continue
            started = time.monotonic()
            record = {
                "provider": provider.provider,
                "configured_model": provider.model,
                "model": None,
                "requests": 0,
            }
            attempts.append(record)
            try:
                if provider.provider == "jev":
                    if not provider.secret:
                        raise ValueError("Missing Jev secret")
                    url = "https://api.typesafe.ai/v1/systemone"
                    headers = {"Authorization": f"Bearer {provider.secret}"}
                elif provider.provider == "onejev":
                    url = _local_url(provider.endpoint)
                    headers = {}
                else:
                    raise ValueError("Unknown AI provider")
                body = {"model": provider.model, "state": state, "questions": questions}
                if images:
                    encoded = [base64.b64encode(image).decode("ascii") for image in images]
                    if provider.provider == "jev":
                        assets = {
                            f"<image-{i}>": {"type": "image", "format": "jpeg", "data_base64": data}
                            for i, data in enumerate(encoded, 1)
                        }
                        headers["TypeSafe-Danger-Zone-Images"] = "true"
                        body.update(assets=assets, state=[*assets, state])
                    else:
                        if not isinstance(state, dict) or "images" in state:
                            raise ValueError("OneJev image state must be an object without images")
                        body.update(
                            media=[
                                {"type": "image", "data": f"data:image/jpeg;base64,{data}"}
                                for data in encoded
                            ],
                            state={
                                **state,
                                "images": [f"<image:{i}>" for i in range(1, len(encoded) + 1)],
                            },
                        )
                limit = max(0, min(retries, 5))
                wait_budget = 30.0
                record["calls"] = []
                for attempt in range(limit + 1):
                    record["requests"] += 1
                    call = {"elapsed_ms": 0}
                    record["calls"].append(call)
                    call_started = time.monotonic()
                    try:
                        request = client.build_request("POST", url, json=body, headers=headers)
                        if provider.provider == "onejev":
                            request.headers.pop("authorization", None)
                        response = client.send(request, auth=None, follow_redirects=False)
                        call["status"] = response.status_code
                        if response.status_code in {429, 500, 502, 503, 504}:
                            now = datetime.now(UTC)
                            delay = _delay(response.headers.get("retry-after"), now)
                            if response.headers.get("retry-after"):
                                try:
                                    record["paused_until"] = (
                                        now + timedelta(seconds=delay)
                                    ).isoformat()
                                except OverflowError:
                                    record["paused_until"] = datetime.max.replace(
                                        tzinfo=UTC
                                    ).isoformat()
                            if attempt < limit and delay <= wait_budget:
                                call["error"] = f"HTTP {response.status_code}"
                                wait_budget -= delay
                                time.sleep(delay)
                                continue
                        response.raise_for_status()
                        reply = response.json()
                        _validate(reply, questions)
                        usage = _usage(reply)
                        if usage is not None:
                            call["usage"] = usage
                        record.pop("paused_until", None)
                        record.update(model=reply.get("model"))
                        if usage is not None:
                            record["usage"] = usage
                        return Result(reply, provider.provider, reply.get("model"), attempts)
                    except httpx2.TransportError as exc:
                        call["error"] = (
                            "AI request timed out"
                            if isinstance(exc, httpx2.TimeoutException)
                            else "AI connection failed"
                        )
                        if attempt < limit:
                            continue
                        raise
                    except (httpx2.HTTPError, ValueError, KeyError, TypeError):
                        call["error"] = "AI request failed or returned invalid response"
                        raise
                    finally:
                        call["elapsed_ms"] = round((time.monotonic() - call_started) * 1000)
            except (httpx2.HTTPError, ValueError, KeyError, TypeError, OSError):
                record["error"] = "AI request failed or returned invalid response"
            finally:
                record["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        raise ProviderFailure(attempts)
    finally:
        if own_client:
            client.close()
