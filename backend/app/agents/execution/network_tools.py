"""Operator-registered, HTTPS-only read requests with DNS pinning."""
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import threading
import time
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, JsonValue

from app.agents.execution.registry import Output, Tool, ToolModel, register


class Endpoint(ToolModel):
    url: str
    response: Literal["json_object", "json_array", "html"]
    credential_env: str | None = None
    method: Literal["GET", "POST"] = "GET"
    fields: dict[str, Literal["string", "integer", "number", "boolean"]] = Field(default_factory=dict)
    response_fields: dict[str, Literal["string", "integer", "number", "boolean"]] = Field(default_factory=dict)


class EndpointInput(ToolModel):
    endpoint: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]


class SubmitInput(EndpointInput):
    fields: dict[str, str | bool | int | float]


class JsonOutput(Output):
    status_code: int
    data: dict[str, JsonValue] | list[JsonValue]


def endpoint_for(identifier):
    endpoints = json.loads(os.getenv("AURA_TOOL_ENDPOINTS", "{}"))
    entry = endpoints.get(identifier)
    if entry is None:
        raise PermissionError("Endpoint is outside the allowlist.")
    endpoint = Endpoint.model_validate(entry)
    url = urlsplit(endpoint.url)
    if (url.scheme != "https" or url.netloc != url.hostname or url.fragment
            or not re.fullmatch(r"[a-z0-9.-]{1,253}", url.hostname or "") or "." not in url.hostname
            or any(ord(char) < 33 or ord(char) > 126 for char in endpoint.url)
            or (endpoint.method == "POST" and (not endpoint.fields or endpoint.response == "html"))
            or endpoint.credential_env and not re.fullmatch(r"AURA_TOOL_CREDENTIAL_[A-Z0-9_]+", endpoint.credential_env)):
        raise PermissionError("Endpoint configuration is invalid.")
    return endpoint


def resolve_public(host):
    import dns.resolver

    addresses = []
    resolver = dns.resolver.Resolver()
    for kind in ("A", "AAAA"):
        answer = resolver.resolve(host + ".", kind, lifetime=0.8, raise_on_no_answer=False, search=False)
        for record in answer:
            address = ipaddress.ip_address(record.address)
            if (not address.is_global or address.is_multicast or address.is_reserved
                    or getattr(address, "ipv4_mapped", None) or address in _NAT64):
                raise PermissionError("Endpoint resolved to a prohibited address.")
            addresses.append(str(address))
    if not addresses:
        raise PermissionError("Endpoint has no public address.")
    return addresses[0]


_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
_rate_lock = threading.Lock()
_recent: dict[str, float] = {}


def validate_fields(fields, schema):
    types = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,)}
    if set(fields) != set(schema) or any(
        type(fields[key]) not in types[kind] or isinstance(fields[key], float) and not math.isfinite(fields[key])
        for key, kind in schema.items()
    ):
        raise ValueError("Fields do not match the registered endpoint schema.")


def authorize_endpoint(operation, request):
    endpoint = endpoint_for(request.endpoint)
    if operation == "browser.inspect":
        if endpoint.response != "html" or endpoint.credential_env or endpoint.method != "GET":
            raise PermissionError("Browser source must be registered as public HTML.")
    elif operation in ("http.post", "browser.submit"):
        if endpoint.method != "POST":
            raise PermissionError("Endpoint is not registered for submission.")
        validate_fields(request.fields, endpoint.fields)
    elif endpoint.method != "GET" or endpoint.response == "html":
        raise PermissionError("Endpoint is not registered for JSON reads.")
    return endpoint


def fetch(endpoint, fields=None):
    if endpoint.method == "POST":
        validate_fields(fields, endpoint.fields)
    url = urlsplit(endpoint.url)
    with _rate_lock:
        now = time.monotonic()
        if now - _recent.get(endpoint.url, -10.0) < 1:
            raise ValueError("Endpoint rate limit exceeded.")
        _recent[endpoint.url] = now
    ip = resolve_public(url.hostname)
    connection = http.client.HTTPSConnection(url.hostname, context=ssl.create_default_context(), timeout=2)
    headers = {"Accept": "text/html" if endpoint.response == "html" else "application/json"}
    if endpoint.credential_env:
        token = os.getenv(endpoint.credential_env)
        if not token or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}", token):
            raise PermissionError("Endpoint credentials are unavailable.")
        headers["Authorization"] = "Bearer " + token
    # TLS still uses the registered hostname for SNI and certificate validation.
    connection._create_connection = lambda _address, timeout, source: socket.create_connection((ip, 443), timeout)
    body = None
    if fields is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(fields, allow_nan=False).encode()
        if len(body) > 32768:
            raise ValueError("Request body exceeds 32 KiB.")
    try:
        connection.connect()
    except Exception:
        connection.close()
        raise
    connected_socket = connection.sock

    def interrupt():
        try:
            connected_socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    timer = threading.Timer(3, interrupt)
    timer.start()
    try:
        path = url.path or "/"
        if url.query:
            path += "?" + url.query
        connection.request(endpoint.method, path, body=body, headers=headers)
        response = connection.getresponse()
        if response.status not in (200, 201) or response.getheader("Content-Encoding", "identity") != "identity":
            raise ValueError("Endpoint returned an unsupported status or encoding.")
        expected = "text/html" if endpoint.response == "html" else "application/json"
        if response.headers.get_content_type() != expected:
            raise ValueError("Endpoint returned the wrong media type.")
        data = response.read(131073)
        if len(data) > 131072:
            raise ValueError("Endpoint response exceeds 128 KiB.")
        return response.status, data
    finally:
        timer.cancel()
        connection.close()


def api_call(_workspace, request, *, submit=False):
    endpoint = authorize_endpoint("http.post" if submit else "http.get", request)
    status, body = fetch(endpoint, request.fields if submit else None)
    data = json.loads(body)
    expected = dict if endpoint.response == "json_object" else list
    if not isinstance(data, expected):
        raise ValueError("JSON response has the wrong shape.")
    if endpoint.response_fields:
        for item in [data] if isinstance(data, dict) else data:
            if not isinstance(item, dict):
                raise ValueError("JSON response rows must be objects.")
            validate_fields(item, endpoint.response_fields)
    return JsonOutput(status_code=status, data=data)


def register_builtins():
    register(Tool("http.get", "Read JSON from one registered HTTPS endpoint.",
                  "network.read", "medium", EndpointInput, JsonOutput, api_call, timeout=12))
    register(Tool("http.post", "Submit an approved JSON body to a registered HTTPS endpoint.",
                  "network.write", "high", SubmitInput, JsonOutput,
                  lambda w, r: api_call(w, r, submit=True), timeout=12))
