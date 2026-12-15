"""생성 결과를 실무 규칙에 맞게 검증하고 다듬는 계층.

모델에게 형식을 지시해도 한 번씩 어긋난다 (코드블록으로 감싸기, 제목 길이 초과,
섹션 헤더 누락). 미션은 '검증 후 재생성 또는 후처리 중 택1' 을 요구하는데
여기서는 후처리를 골랐다. 재생성은 API 를 한 번 더 부르는 일이고,
형식 위반은 대부분 글자 수·헤더 문제라서 코드로 고치는 편이 싸고 확실하다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .prompts import (
    COMMIT_SUBJECT_HARD,
    COMMIT_SUBJECT_SOFT,
    PR_SECTIONS,
    PR_TITLE_MAX,
    Convention,
)


@dataclass
class PolishReport:
    """후처리로 고친 것과, 사람이 직접 봐야 할 것."""

    fixes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def strip_fences(text: str) -> tuple[str, bool]:
    """전체를 감싼 ``` 코드블록을 벗긴다."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        lines = lines[1:]
        while lines and lines[-1].strip().startswith("```"):
            lines.pop()
        return "\n".join(lines).strip(), True
    return stripped, False


def _shorten(text: str, limit: int) -> str:
    """limit 자를 넘으면 가능하면 공백 경계에서 자른다."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut[limit // 2:]:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" -,:;")


def _as_bullet(line: str) -> str:
    return re.sub(r"^\s*[-*•]\s*", "", line).strip()


# ── 커밋 메시지 ───────────────────────────────────────────────────
@dataclass
class CommitDraft:
    subject: str
    bullets: list[str] = field(default_factory=list)

    def render(self) -> str:
        out = self.subject
        if self.bullets:
            out += "\n\n" + "\n".join(f"- {b}" for b in self.bullets)
        return out


def polish_commit(raw: str, conv: Convention) -> tuple[CommitDraft, PolishReport]:
    report = PolishReport()
    text, fenced = strip_fences(raw)
    if fenced:
        report.fixes.append("모델이 감싼 코드블록(```) 표시를 제거했다")

    lines = [ln.rstrip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln.strip() != ""] or [""]

    subject = lines[0].strip().strip('"').strip("'")
    if subject.endswith("."):
        subject = subject[:-1]
        report.fixes.append("제목 끝의 마침표를 제거했다")

    if len(subject) > COMMIT_SUBJECT_HARD:
        before = len(subject)
        subject = _shorten(subject, COMMIT_SUBJECT_HARD)
        report.fixes.append(
            f"커밋 제목이 {before}자여서 최대 {COMMIT_SUBJECT_HARD}자로 잘랐다"
        )
    elif len(subject) > COMMIT_SUBJECT_SOFT:
        report.warnings.append(
            f"커밋 제목이 {len(subject)}자다 (권장 {COMMIT_SUBJECT_SOFT}자 이내, 최대 {COMMIT_SUBJECT_HARD}자)"
        )

    # types 가 비어 있으면 접두사를 쓰지 않는 컨벤션이다. 검사하지 않는다.
    if conv.types:
        if ":" in subject:
            prefix = subject.split(":", 1)[0].split("(", 1)[0].strip()
            if prefix not in conv.types:
                report.warnings.append(
                    f"제목 접두사 '{prefix}' 가 컨벤션 목록에 없다 "
                    f"(허용: {', '.join(conv.types)})"
                )
        else:
            report.warnings.append(
                f"제목에 접두사가 없다 (허용: {', '.join(conv.types)})"
            )

    bullets = [_as_bullet(ln) for ln in lines[1:] if _as_bullet(ln)]
    lo, hi = conv.body_bullets
    if len(bullets) > hi:
        if hi == 0:
            report.fixes.append(
                f"컨벤션이 제목 한 줄만 쓰도록 되어 있어 본문 {len(bullets)}줄을 덜어냈다"
            )
        else:
            report.fixes.append(f"본문 불릿이 {len(bullets)}개여서 상위 {hi}개만 남겼다")
        bullets = bullets[:hi]
    elif bullets and len(bullets) < lo:
        report.warnings.append(f"본문 불릿이 {len(bullets)}개다 (컨벤션 {lo}개 이상)")
    # 상한이 0이면 "제목 한 줄만 쓴다"는 컨벤션이므로 비어 있는 게 정상이다.
    if not bullets and hi > 0:
        report.warnings.append("본문이 비어 있다 (미션 기준상 본문은 선택이지만 요약 근거가 약해진다)")

    _warn_banned(subject + "\n" + "\n".join(bullets), conv, report)
    return CommitDraft(subject=subject, bullets=bullets), report


# ── PR 초안 ───────────────────────────────────────────────────────
@dataclass
class PRDraft:
    title: str
    sections: dict[str, list[str]] = field(default_factory=dict)
    tail: str = ""   # Checklist 등 템플릿 뒤쪽

    def render_body(self) -> str:
        chunks = []
        for name in PR_SECTIONS:
            items = self.sections.get(name) or []
            body = "\n".join(f"- {i}" for i in items)
            chunks.append(f"## {name}\n{body}")
        out = "\n\n".join(chunks)
        if self.tail:
            out += "\n\n" + self.tail.strip()
        return out


_SECTION_RE = re.compile(r"(?mi)^\s{0,3}#{1,4}\s*(Why|What|How\s*to\s*Test)\s*$")


def polish_pr(raw: str, conv: Convention) -> tuple[PRDraft, PolishReport]:
    report = PolishReport()
    text, fenced = strip_fences(raw)
    if fenced:
        report.fixes.append("모델이 감싼 코드블록(```) 표시를 제거했다")

    # 첫 섹션 헤더 앞쪽을 제목으로 본다.
    first = _SECTION_RE.search(text)
    head = text[: first.start()] if first else text
    body_text = text[first.start():] if first else ""

    head_lines = [ln.strip() for ln in head.splitlines() if ln.strip()]
    title = head_lines[0] if head_lines else ""
    title = re.sub(r"^#+\s*", "", title).strip().strip('"').strip("'")
    if title.lower().startswith(("pr title", "제목")):
        title = re.sub(r"^[^:：]*[:：]\s*", "", title)
        report.fixes.append("제목 앞의 라벨 표기를 제거했다")
    if len(title) > PR_TITLE_MAX:
        before = len(title)
        title = _shorten(title, PR_TITLE_MAX)
        report.fixes.append(f"PR 제목이 {before}자여서 최대 {PR_TITLE_MAX}자로 잘랐다")

    # 섹션 분해
    sections: dict[str, list[str]] = {}
    tail = ""
    if body_text:
        marks = list(_SECTION_RE.finditer(body_text))
        for idx, m in enumerate(marks):
            raw_name = re.sub(r"\s+", " ", m.group(1)).strip().lower()
            name = {"why": "Why", "what": "What", "how to test": "How to Test"}[raw_name]
            end = marks[idx + 1].start() if idx + 1 < len(marks) else len(body_text)
            chunk = body_text[m.end():end]
            items: list[str] = []
            for ln in chunk.splitlines():
                if ln.strip().startswith("#"):
                    break
                b = _as_bullet(ln)
                if b and ln.strip().startswith(("-", "*", "•")):
                    items.append(b)
                elif b and not items:
                    items.append(b)  # 불릿 기호 없이 쓴 첫 줄은 불릿으로 승격
            sections[name] = items
        last_end = marks[-1].end() if marks else 0
        tail_match = re.search(r"(?mi)^\s{0,3}#{1,4}\s*Checklist\s*$", body_text[last_end:])
        if tail_match:
            tail = body_text[last_end + tail_match.start():].strip()

    for name in PR_SECTIONS:
        if name not in sections:
            sections[name] = []
            report.fixes.append(f"'## {name}' 섹션 헤더가 없어 빈 섹션을 채워 넣었다")
        if not sections[name]:
            sections[name] = [f"(작성 필요) {name} 내용을 모델이 채우지 못했다 — 직접 보완할 것"]
            report.warnings.append(f"'{name}' 섹션에 불릿이 없어 자리표시자를 넣었다")

    _warn_banned(title + "\n" + "\n".join(sum(sections.values(), [])), conv, report)
    return PRDraft(title=title, sections=sections, tail=tail), report


def _warn_banned(text: str, conv: Convention, report: PolishReport) -> None:
    hit = [w for w in conv.banned_words if w and w.lower() in text.lower()]
    if hit:
        report.warnings.append("컨벤션 금지 표현이 포함되었다: " + ", ".join(hit))
