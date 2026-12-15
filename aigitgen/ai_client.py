"""AI API(Gemini) 를 REST 로 호출하는 계층.

표준 라이브러리만 쓴다 (urllib.request). 외부 SDK 를 끼우지 않은 이유는
'요청 구성 → 응답 처리 → 예외 대응' 흐름을 코드에서 직접 볼 수 있어야
과제 목표 1번을 설명할 수 있기 때문이다.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

API_KEY_ENV = "AI_API_KEY"
BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TOKENS = 1024
DEFAULT_TIMEOUT = 60


class AIKeyMissing(RuntimeError):
    """환경변수에 API Key 가 없을 때."""


class AIRequestError(RuntimeError):
    """요청 자체가 실패했거나 쓸 수 있는 응답이 아닐 때."""


def read_api_key() -> str:
    """환경변수에서만 키를 읽는다. 코드에 하드코딩하지 않는다."""
    key = os.environ.get(API_KEY_ENV, "").strip()
    if not key:
        raise AIKeyMissing(
            f"{API_KEY_ENV} 환경변수가 설정되지 않았습니다.\n"
            f'     예) export {API_KEY_ENV}="YOUR_KEY"'
        )
    return key


@dataclass
class GenParams:
    """CLI 옵션으로 바뀌는 호출 파라미터."""

    model: str = DEFAULT_MODEL
    temperature: float = DEFAULT_TEMPERATURE
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout: int = DEFAULT_TIMEOUT


class AIClient:
    """호출 횟수를 세는 얇은 REST 클라이언트."""

    def __init__(self, params: GenParams, api_key: str | None = None) -> None:
        self.params = params
        self._api_key = api_key or read_api_key()
        self.call_count = 0

    # --- 요청 구성 -----------------------------------------------------
    def _build_body(self, system: str, user: str) -> bytes:
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": self.params.temperature,
                "maxOutputTokens": self.params.max_tokens,
            },
        }
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    # --- 응답 처리 -----------------------------------------------------
    @staticmethod
    def _extract_text(data: dict) -> str:
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise AIRequestError(
                f"AI 응답에 결과가 없습니다 (차단 사유: {reason or '불명'})."
            )
        cand = candidates[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            finish = cand.get("finishReason", "불명")
            hint = " --max-tokens 값을 늘려 보세요." if finish == "MAX_TOKENS" else ""
            raise AIRequestError(f"AI 응답 본문이 비어 있습니다 (finishReason: {finish}).{hint}")
        return text

    # --- 실제 호출 -----------------------------------------------------
    def generate(self, system: str, user: str) -> str:
        """프롬프트 1쌍으로 텍스트 1개를 생성한다. 호출 1회 = call_count 1 증가."""
        url = f"{BASE_URL}/{self.params.model}:generateContent"
        req = urllib.request.Request(
            url,
            data=self._build_body(system, user),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self._api_key,
            },
            method="POST",
        )
        self.call_count += 1
        try:
            with urllib.request.urlopen(req, timeout=self.params.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise AIRequestError(self._http_message(exc)) from exc
        except urllib.error.URLError as exc:
            raise AIRequestError(
                f"네트워크 오류로 AI API 에 연결하지 못했습니다: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise AIRequestError(
                f"AI API 응답이 {self.params.timeout}초 안에 오지 않았습니다."
            ) from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AIRequestError(f"AI 응답을 JSON 으로 해석하지 못했습니다: {raw[:200]}") from exc
        return self._extract_text(data)

    @staticmethod
    def _http_message(exc: urllib.error.HTTPError) -> str:
        """HTTP 오류 본문에서 원인을 꺼내 한 줄로 만든다."""
        try:
            body = exc.read().decode("utf-8")
            message = (json.loads(body).get("error") or {}).get("message", "")
        except Exception:  # 본문이 JSON 이 아닐 수도 있다
            message = ""
        base = f"AI API 요청 실패 (HTTP {exc.code})"
        if message:
            base += f": {message}"
        if exc.code in (401, 403):
            base += f"\n     {API_KEY_ENV} 값이 올바른지 확인하세요."
        elif exc.code == 404:
            base += "\n     --model 값이 현재 사용 가능한 모델인지 확인하세요."
        elif exc.code == 429:
            base += "\n     요청 한도를 초과했습니다. 잠시 후 다시 실행하세요."
        return base
