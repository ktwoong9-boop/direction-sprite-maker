"""ChatGPT image edit API (OpenAI /v1/images/edits)."""

from __future__ import annotations

import base64
from typing import Any

import httpx

API_BASE = "https://api.openai.com/v1"
IMAGE_TIMEOUT = httpx.Timeout(300.0, connect=30.0)


class OpenAIError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def test_api_key(api_key: str) -> str:
    key = _require_key(api_key)
    response = _request("GET", "/models", key)
    payload = response.json()
    count = len(payload.get("data") or [])
    return f"연결됨. 이 키로 모델 {count}개를 확인할 수 있습니다."


def edit_character_sheet(
    api_key: str,
    *,
    prompt: str,
    model: str,
    size: str,
    quality: str,
    image_bytes: bytes | None = None,
    mime_type: str = "image/png",
    images: list[tuple[str, bytes, str]] | None = None,
) -> bytes:
    key = _require_key(api_key)
    sheets = _image_list(image_bytes, mime_type, images)
    try:
        payload = _edit_multipart(
            key,
            images=sheets,
            prompt=prompt,
            model=model,
            size=size,
            quality=quality,
        )
    except OpenAIError as exc:
        if exc.status_code not in (400, 415, 422):
            raise
        payload = _edit_json(
            key,
            images=sheets,
            prompt=prompt,
            model=model,
            size=size,
            quality=quality,
        )
    data = payload.get("data") or []
    if not data or not data[0].get("b64_json"):
        raise OpenAIError("이미지 데이터를 받지 못했습니다.")
    return base64.b64decode(data[0]["b64_json"])


def _image_list(
    image_bytes: bytes | None,
    mime_type: str,
    images: list[tuple[str, bytes, str]] | None,
) -> list[tuple[str, bytes, str]]:
    if images:
        return images
    if image_bytes is None:
        raise OpenAIError("편집할 이미지가 없습니다.")
    return [("reference.png", image_bytes, mime_type)]


def _edit_multipart(
    api_key: str,
    *,
    images: list[tuple[str, bytes, str]],
    prompt: str,
    model: str,
    size: str,
    quality: str,
) -> dict[str, Any]:
    fields = {
        "model": model,
        "prompt": prompt,
        "size": size,
        "quality": quality,
        "background": "transparent",
        "output_format": "png",
        "n": "1",
    }
    files = [("image[]", (name, data, mime)) for name, data, mime in images]
    response = _request("POST", "/images/edits", api_key, data=fields, files=files)
    return response.json()


def _edit_json(
    api_key: str,
    *,
    images: list[tuple[str, bytes, str]],
    prompt: str,
    model: str,
    size: str,
    quality: str,
) -> dict[str, Any]:
    encoded_images = []
    for _name, data, mime in images:
        encoded = base64.standard_b64encode(data).decode("ascii")
        encoded_images.append({"image_url": f"data:{mime};base64,{encoded}"})
    body = {
        "images": encoded_images,
        "prompt": prompt,
        "model": model,
        "size": size,
        "quality": quality,
        "background": "transparent",
        "output_format": "png",
        "n": 1,
    }
    response = _request("POST", "/images/edits", api_key, json_body=body)
    return response.json()


def _require_key(api_key: str) -> str:
    key = api_key.strip()
    if not key:
        raise OpenAIError("API 키가 없습니다. API 설정에서 OpenAI 키를 입력하세요.")
    return key


def _request(
    method: str,
    path: str,
    api_key: str,
    *,
    data: dict[str, str] | None = None,
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
    json_body: dict[str, Any] | None = None,
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        with httpx.Client(timeout=IMAGE_TIMEOUT) as client:
            response = client.request(
                method,
                f"{API_BASE}{path}",
                headers=headers,
                data=data,
                files=files,
                json=json_body,
            )
    except httpx.TimeoutException as exc:
        raise OpenAIError("이미지 응답 대기 시간이 초과되었습니다. 크기를 1024로 낮춘 뒤 다시 시도하세요.") from exc
    except httpx.HTTPError as exc:
        raise OpenAIError(f"OpenAI 서버에 연결할 수 없습니다. 네트워크를 확인하세요. ({exc})") from exc

    if response.status_code >= 400:
        raise OpenAIError(_error_message(response), response.status_code)
    return response


def _error_message(response: httpx.Response) -> str:
    message = ""
    try:
        payload = response.json()
        error = payload.get("error") or {}
        message = str(error.get("message") or "")
    except ValueError:
        message = response.text[:300]
    if response.status_code == 401:
        return "API 키가 올바르지 않습니다. platform.openai.com에서 키를 확인하세요."
    if response.status_code == 429:
        return "요청 한도를 초과했습니다. 잠시 후 다시 시도하거나 품질을 low로 낮추세요."
    if message:
        return f"API 오류 ({response.status_code}): {message}"
    return f"API 오류 ({response.status_code})"
