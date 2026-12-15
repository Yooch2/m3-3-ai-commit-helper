"""팀 컨벤션을 설정 파일에서 읽어 들이는 계층 (보너스 2).

미션 예시는 `.ai-gitgen.yml` 이지만 YAML 파서는 표준 라이브러리에 없다.
이 프로젝트는 외부 의존성 0개를 유지하기로 했으므로 같은 역할을 하는
`.ai-gitgen.json` 을 쓴다 (미션 문구: "`.ai-gitgen.yml` 같은 설정 파일").

컨벤션은 프롬프트의 [팀 컨벤션] 블록으로 그대로 들어간다.
즉 설정 파일을 바꾸면 모델에게 가는 지시문이 바뀐다.
"""

from __future__ import annotations

import json
from pathlib import Path

from .prompts import DEFAULT_CONVENTION, Convention

CONFIG_NAME = ".ai-gitgen.json"

_TUPLE_FIELDS = {"types", "pr_checklist", "banned_words", "extra_rules"}
_SCALAR_FIELDS = {"name", "scope", "language", "subject_style"}


class ConventionError(RuntimeError):
    """설정 파일을 읽을 수 없거나 형식이 맞지 않을 때."""


def find_config(repo_root: str, explicit: str | None = None) -> Path | None:
    """명시 경로가 있으면 그것을, 없으면 저장소 루트의 기본 파일을 찾는다."""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ConventionError(f"컨벤션 설정 파일을 찾을 수 없습니다: {path}")
        return path
    default = Path(repo_root) / CONFIG_NAME
    return default if default.is_file() else None


def load(path: Path | None) -> tuple[Convention, list[str]]:
    """설정 파일을 Convention 으로 바꾼다. (컨벤션, 안내 메시지들) 를 돌려준다."""
    if path is None:
        return DEFAULT_CONVENTION, []

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConventionError(f"{path} 의 JSON 형식이 올바르지 않습니다: {exc}") from exc
    except OSError as exc:
        raise ConventionError(f"{path} 를 읽지 못했습니다: {exc}") from exc

    if not isinstance(data, dict):
        raise ConventionError(f"{path} 최상위는 객체({{...}})여야 합니다.")

    notes: list[str] = []
    kwargs: dict[str, object] = {}
    known = _TUPLE_FIELDS | _SCALAR_FIELDS | {"body_bullets"}

    for key, value in data.items():
        if key not in known:
            notes.append(f"알 수 없는 설정 키를 건너뜀: {key}")
            continue
        if key in _TUPLE_FIELDS:
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ConventionError(f"{path}: '{key}' 는 문자열 목록이어야 합니다.")
            kwargs[key] = tuple(value)
        elif key == "body_bullets":
            if (not isinstance(value, list) or len(value) != 2
                    or not all(isinstance(v, int) for v in value)):
                raise ConventionError(f"{path}: 'body_bullets' 는 [최소, 최대] 정수 2개여야 합니다.")
            kwargs[key] = (value[0], value[1])
        else:
            if not isinstance(value, str):
                raise ConventionError(f"{path}: '{key}' 는 문자열이어야 합니다.")
            kwargs[key] = value

    if kwargs.get("scope") not in (None, "required", "optional", "none"):
        raise ConventionError(f"{path}: 'scope' 는 required | optional | none 중 하나여야 합니다.")

    notes.insert(0, f"컨벤션 적용: {path} (name={kwargs.get('name', 'unnamed')})")
    return Convention(**kwargs), notes  # type: ignore[arg-type]


def resolve(repo_root: str, explicit: str | None = None) -> tuple[Convention, list[str]]:
    """탐색과 적재를 한 번에."""
    return load(find_config(repo_root, explicit))
