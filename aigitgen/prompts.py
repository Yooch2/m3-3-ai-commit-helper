"""프롬프트를 조립하는 계층 — 이 미션의 본체.

같은 모델, 같은 diff 라도 '무엇을 어떤 순서로 넣느냐'에 따라 결과가 달라진다.
그래서 입력을 네 덩어리로 나눠 조립한다.
  1) 역할과 출력 형식 (system)   : 매 호출 동일, 형식을 강제한다
  2) 팀 컨벤션                   : 접두사·스코프·톤 (설정으로 교체 가능)
  3) 변경 맥락                   : 브랜치, 파일 목록, 변경 이유
  4) diff                        : 가장 길고 가장 마지막. 앞의 지시를 밀어내지 않게 뒤에 둔다
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .git_ctx import GitChanges

# ── 출력 길이·형식 규칙 (polish 모듈의 검증 기준과 같은 값을 써야 한다) ──
COMMIT_SUBJECT_SOFT = 50
COMMIT_SUBJECT_HARD = 72
PR_TITLE_MAX = 80
PR_SECTIONS = ("Why", "What", "How to Test")


@dataclass
class Convention:
    """팀 커밋/PR 규칙. 기본값은 Conventional Commits 를 따른다."""

    name: str = "default"
    types: tuple[str, ...] = ("feat", "fix", "docs", "style", "refactor", "test", "chore")
    scope: str = "optional"          # required | optional | none
    language: str = "한국어"
    subject_style: str = "명사형으로 끝낸다 (예: ... 기능 추가). 마침표를 쓰지 않는다."
    body_bullets: tuple[int, int] = (2, 4)
    pr_checklist: tuple[str, ...] = ()
    banned_words: tuple[str, ...] = ("놀라운", "완벽한", "최고의", "혁신적인", "blazingly fast")
    extra_rules: tuple[str, ...] = field(default_factory=tuple)

    def describe(self) -> str:
        lines = [
            f"- 커밋 제목 접두사는 다음 중 하나만 쓴다: {', '.join(self.types)}",
            f"- 스코프 표기: {self.scope}"
            + ("  (예: feat(cli): ...)" if self.scope != "none" else ""),
            f"- 작성 언어: {self.language}",
            f"- 제목 문체: {self.subject_style}",
            f"- 본문 불릿은 {self.body_bullets[0]}~{self.body_bullets[1]}개로 쓴다",
        ]
        if self.banned_words:
            lines.append(
                "- 과장 표현을 쓰지 않는다. 금지어: " + ", ".join(self.banned_words)
            )
        lines.extend(f"- {rule}" for rule in self.extra_rules)
        return "\n".join(lines)


DEFAULT_CONVENTION = Convention()


# ── system 프롬프트 ────────────────────────────────────────────────
def commit_system(conv: Convention) -> str:
    return f"""\
너는 Git 커밋 메시지를 쓰는 시니어 개발자다. 주어진 변경 사항만 근거로 쓴다.

[팀 컨벤션]
{conv.describe()}

[출력 형식 — 정확히 이대로만 출력한다]
1줄째: 커밋 제목. {COMMIT_SUBJECT_SOFT}자 이내를 목표로 하고 {COMMIT_SUBJECT_HARD}자를 넘기지 않는다.
2줄째: 빈 줄
3줄째부터: 본문. 각 줄은 "- " 로 시작하는 불릿.
 - 본문에는 변경된 파일 또는 모듈 이름을 1~3개 언급한다.
 - 핵심 변경 사항을 요약한다.

설명, 인사말, 코드블록(```), 따옴표로 감싸기를 하지 않는다.
diff 에 없는 내용을 지어내지 않는다. 확실하지 않으면 쓰지 않는다."""


def pr_system(conv: Convention) -> str:
    checklist = ""
    if conv.pr_checklist:
        items = "\n".join(f"- [ ] {c}" for c in conv.pr_checklist)
        checklist = f"\n\n## Checklist\n{items}\n위 체크리스트를 본문 맨 끝에 그대로 덧붙인다."
    return f"""\
너는 Pull Request 설명을 쓰는 시니어 개발자다. 주어진 변경 사항만 근거로 쓴다.

[팀 컨벤션]
{conv.describe()}

[출력 형식 — 정확히 이대로만 출력한다]
1줄째: PR 제목. {PR_TITLE_MAX}자를 넘기지 않는다.
2줄째: 빈 줄
3줄째부터: 아래 세 섹션을 이 순서, 이 철자 그대로 쓴다.

## Why
- (변경이 필요했던 배경. 최소 1개)

## What
- (핵심 변경 사항. 최소 1개)

## How to Test
- (검증 절차를 명령어 수준으로. 최소 1개){checklist}

설명, 인사말, 코드블록(```)으로 전체를 감싸는 일을 하지 않는다.
diff 에 없는 내용을 지어내지 않는다."""


# ── user 프롬프트 ──────────────────────────────────────────────────
def _context_block(changes: GitChanges, why: str | None) -> str:
    parts = [f"[브랜치] {changes.branch}"]
    if why:
        parts.append(f"[작업자가 밝힌 변경 이유] {why}")
    parts.append(
        "[git status --short]\n"
        + (changes.status_text.rstrip() or "(출력 없음)")
    )
    if changes.untracked:
        parts.append(
            "[참고] 다음 파일은 아직 git 이 추적하지 않아 diff 에 내용이 없다. "
            "파일 이름만 보고 판단한다: " + ", ".join(changes.untracked)
        )
    return "\n\n".join(parts)


def commit_user(changes: GitChanges, diff_text: str, why: str | None = None) -> str:
    return (
        _context_block(changes, why)
        + "\n\n[git diff]\n"
        + (diff_text.rstrip() or "(diff 없음 — 위 파일 목록만 근거로 작성한다)")
        + "\n\n위 변경 사항에 대한 커밋 메시지를 출력 형식대로 작성하라."
    )


def pr_user(changes: GitChanges, diff_text: str, why: str | None = None) -> str:
    return (
        _context_block(changes, why)
        + "\n\n[git diff]\n"
        + (diff_text.rstrip() or "(diff 없음 — 위 파일 목록만 근거로 작성한다)")
        + "\n\n위 변경 사항에 대한 Pull Request 제목과 본문을 출력 형식대로 작성하라."
    )
