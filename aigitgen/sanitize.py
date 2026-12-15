"""프롬프트로 나가기 전에 diff 를 손보는 계층.

diff 는 그대로 외부 API 로 나가는 데이터다. 그래서 두 가지를 한다.
 (A) 민감정보로 보이는 문자열을 정규표현식으로 마스킹한다.
 (B) 전송량을 파일 수·줄 수 기준으로 자른다.
둘 다 숫자 기준을 밖에서 바꿀 수 있게 SafetyPolicy 로 뺐다.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

# (이름, 정규식, 치환형태) — 이름은 보고서에 그대로 찍힌다.
MASK_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("PEM 개인키 블록",
     re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
     "[MASKED:PRIVATE_KEY]"),
    ("JWT 토큰",
     re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
     "[MASKED:JWT]"),
    ("Google API Key",
     re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "[MASKED:GOOGLE_API_KEY]"),
    ("Google AI Studio Key",
     re.compile(r"\bAQ\.[A-Za-z0-9_.-]{20,}"), "[MASKED:GOOGLE_AI_KEY]"),
    ("Anthropic API Key",
     re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"), "[MASKED:ANTHROPIC_API_KEY]"),
    ("OpenAI API Key",
     re.compile(r"\bsk-(?!ant-)[A-Za-z0-9_-]{20,}"), "[MASKED:OPENAI_API_KEY]"),
    ("GitHub Token",
     re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[MASKED:GITHUB_TOKEN]"),
    ("AWS Access Key ID",
     re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[MASKED:AWS_ACCESS_KEY_ID]"),
    ("Slack Token",
     re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), "[MASKED:SLACK_TOKEN]"),
    ("Bearer 토큰",
     re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{16,}"), "Bearer [MASKED:TOKEN]"),
    # key = value 형태의 비밀값. 값 쪽만 가린다.
    # 키 이름 앞뒤로 접두·접미가 붙어도 (MY_API_KEY, aws_secret_access_key) 잡히게,
    # '_' 를 단어 경계로 보는 lookbehind 와 양쪽 꼬리 허용을 넣었다.
    ("비밀값 대입문(따옴표)",
     re.compile(r"""(?ix)
        (?<![A-Za-z0-9])
        ( (?:[A-Za-z0-9]+[_.-])*
          (?: api[_-]?key | secret | token | password | passwd | pwd
            | credential | authorization | private[_-]?key )
          [A-Za-z0-9_.-]*
          \s*[:=]\s* )
        (["'])([^\r\n]{4,}?)\2
     """), r"\1\2[MASKED:SECRET]\2"),
    ("비밀값 대입문",
     re.compile(r"""(?ix)
        (?<![A-Za-z0-9])
        ( (?:[A-Za-z0-9]+[_.-])*
          (?: api[_-]?key | secret | token | password | passwd | pwd
            | credential | authorization | private[_-]?key )
          [A-Za-z0-9_.-]*
          \s*[:=]\s* )
        (?!\d+\s*$)([^\s"',;]{8,})
     """), r"\1[MASKED:SECRET]"),
    ("이메일 주소",
     re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[MASKED:EMAIL]"),
    ("주민등록번호 형태",
     re.compile(r"\b\d{6}-[1-4]\d{6}\b"), "[MASKED:RRN]"),
    ("휴대전화번호",
     re.compile(r"\b01[016-9]-?\d{3,4}-?\d{4}\b"), "[MASKED:PHONE]"),
]

# 값 자체가 통째로 비밀이거나, 보내 봐야 의미 없는 파일들
DEFAULT_EXCLUDE_GLOBS: tuple[str, ...] = (
    ".env", ".env.*", "*.env",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore",
    "*.lock", "package-lock.json", "yarn.lock", "poetry.lock", "pnpm-lock.yaml",
    "*.min.js", "*.min.css", "*.map",
    "id_rsa", "id_ed25519", "*credentials*", "*secrets*",
)


@dataclass
class SafetyPolicy:
    """safe-mode 정책. 숫자 기준은 CLI 옵션으로 덮어쓸 수 있다."""

    mask: bool = True
    max_files: int = 10
    max_lines: int = 200
    exclude_globs: tuple[str, ...] = DEFAULT_EXCLUDE_GLOBS

    @classmethod
    def off(cls) -> "SafetyPolicy":
        """--no-safe-mode: 마스킹도 자르기도 하지 않는다 (비교 실험용)."""
        return cls(mask=False, max_files=0, max_lines=0, exclude_globs=())


@dataclass
class SanitizeReport:
    """무엇을 얼마나 가렸고 잘랐는지. 로그와 README 증빙에 쓴다."""

    masked: dict[str, int] = field(default_factory=dict)
    excluded_files: list[str] = field(default_factory=list)
    dropped_files: list[str] = field(default_factory=list)
    original_lines: int = 0
    sent_lines: int = 0
    truncated: bool = False

    @property
    def masked_total(self) -> int:
        return sum(self.masked.values())

    def summary_lines(self) -> list[str]:
        out = []
        if self.masked:
            detail = ", ".join(f"{k} {v}건" for k, v in self.masked.items())
            out.append(f"민감정보 마스킹 {self.masked_total}건 ({detail})")
        if self.excluded_files:
            out.append(f"정책상 제외한 파일 {len(self.excluded_files)}개: "
                       + ", ".join(self.excluded_files))
        if self.dropped_files:
            out.append(f"파일 수 제한으로 생략 {len(self.dropped_files)}개: "
                       + ", ".join(self.dropped_files))
        if self.truncated:
            out.append(f"줄 수 제한으로 {self.original_lines}줄 → {self.sent_lines}줄만 전송")
        return out


def _unquote(path: str) -> str:
    """git 이 따옴표로 감싼 경로("a\\342\\200\\246.env")를 원래 문자열로 되돌린다.

    `-c core.quotepath=false` 로 호출하지만, 공백이 든 경로는 여전히
    따옴표로 감싸져 오기 때문에 여기서 한 번 더 벗긴다.
    """
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        try:
            return path[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
        except (UnicodeDecodeError, UnicodeEncodeError):
            return path[1:-1]
    return path


def _file_blocks(diff_text: str) -> list[tuple[list[str] | None, str]]:
    """diff 전문을 [(경로목록, 블록문자열)] 로 쪼갠다.

    경로를 읽지 못하면 None 을 돌려준다. 호출부는 이때 블록을 버린다(fail closed).
    헤더를 못 읽었다는 건 어떤 파일인지 모른다는 뜻이고,
    모르는 파일을 외부 API 로 보내는 쪽이 훨씬 위험하다.
    """
    if not diff_text.strip():
        return []
    chunks = re.split(r"(?m)^(?=diff --git )", diff_text)
    blocks: list[tuple[list[str] | None, str]] = []
    for chunk in chunks:
        if not chunk.strip():
            continue
        m = re.match(r'diff --git (?:"?a/)(.+?)"? (?:"?b/)(.+?)"?(?:\n|$)', chunk)
        if not m:
            blocks.append((None, chunk))
            continue
        paths = [_unquote(m.group(1)), _unquote(m.group(2))]
        blocks.append((paths, chunk))
    return blocks


def _is_excluded(path: str, globs: tuple[str, ...]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(name, g) for g in globs)


def _any_excluded(paths: list[str], globs: tuple[str, ...]) -> bool:
    """a/ 와 b/ 중 한쪽이라도 제외 대상이면 블록 전체를 버린다 (파일 이름 변경 대응)."""
    return any(_is_excluded(p, globs) for p in paths)


def mask_text(text: str) -> tuple[str, dict[str, int]]:
    """민감정보 패턴을 치환하고 (결과, 패턴별 건수) 를 돌려준다."""
    counts: dict[str, int] = {}
    for name, pattern, repl in MASK_RULES:
        text, n = pattern.subn(repl, text)
        if n:
            counts[name] = counts.get(name, 0) + n
    return text, counts


def sanitize_diff(diff_text: str, policy: SafetyPolicy) -> tuple[str, SanitizeReport]:
    """정책에 따라 diff 를 가리고 자른다."""
    report = SanitizeReport(original_lines=len(diff_text.splitlines()))

    blocks = _file_blocks(diff_text)
    if not blocks:
        report.sent_lines = report.original_lines
        return diff_text, report

    kept: list[str] = []
    for paths, block in blocks:
        if paths is None:
            # 경로를 못 읽은 블록은 보내지 않는다. 제외 규칙을 우회할 길을 남기지 않는다.
            report.excluded_files.append("(헤더 해석 실패 블록)")
            continue
        path = paths[-1]
        if policy.exclude_globs and _any_excluded(paths, policy.exclude_globs):
            report.excluded_files.append(path)
            continue
        if policy.max_files and len(kept) >= policy.max_files:
            report.dropped_files.append(path)
            continue
        kept.append(block)

    text = "".join(kept)

    if policy.mask:
        text, report.masked = mask_text(text)

    if policy.max_lines:
        lines = text.splitlines()
        if len(lines) > policy.max_lines:
            text = "\n".join(lines[: policy.max_lines])
            text += f"\n... (이하 {len(lines) - policy.max_lines}줄 생략: safe-mode 줄 수 제한)"
            report.truncated = True

    report.sent_lines = len(text.splitlines())
    return text, report
