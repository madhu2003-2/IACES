"""IACES dashboard connection settings and readable response errors."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from requests import Response


class APIResponseError(RuntimeError):
    """The server replied, but its response cannot be used by IACES."""


def default_api_url(config_path: Path | None = None) -> str:
    """Read this project's .env; explicit process settings win, including hosting."""
    settings = dotenv_values(config_path or Path(__file__).resolve().parents[2] / '.env')
    explicit = os.getenv('FITPREDICT_API_URL') or settings.get('FITPREDICT_API_URL')
    if explicit:
        return explicit.strip().rstrip('/')
    port = os.getenv('FLASK_PORT') or settings.get('FLASK_PORT') or '5001'
    return f'http://127.0.0.1:{port}'


def read_api_json(response: Response) -> dict[str, Any]:
    """Distinguish a web page, a broken response and a JSON API error."""
    try:
        payload = response.json()
    except ValueError as exc:
        html = 'text/html' in response.headers.get('Content-Type', '').lower()
        html = html or response.text.lstrip().startswith('<')
        detail = 'a web page instead of JSON' if html else 'an empty or unreadable response'
        raise APIResponseError(
            f'The server returned {detail} (HTTP {response.status_code}). '
            'Check the Flask API address in Connection. Use the IACES backend address, '
            'usually http://127.0.0.1:5001, rather than the dashboard address.'
        ) from exc
    if not isinstance(payload, dict):
        raise APIResponseError(
            'The server returned an unexpected response format. '
            'Check that the Flask API address points to the IACES backend.'
        )
    return payload


def validate_health(payload: dict[str, Any]) -> None:
    # Also accept older IACES servers that predate the service identifier.
    legacy = (payload.get('service') is None and payload.get('success') is True
              and isinstance(payload.get('model_available'), bool))
    if payload.get('service') != 'iaces-api' and not legacy:
        raise APIResponseError(
            'This address is responding, but it is not the IACES API. '
            'Set Flask API address to the IACES backend, usually http://127.0.0.1:5001.'
        )
