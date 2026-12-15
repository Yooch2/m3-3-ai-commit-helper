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


_HEADER_RE = re.compile(
    r'(?m)^diff --git (?:"a/(?P<qa>[^"]*)"|a/(?P<a>\S+)) (?:"b/(?P<qb>[^"]*)"|b/(?P<b>\S+))'
)
_MARKER_RE = re.compile(r'(?m)^(?:---|\+\+\+) (?:"?[ab]/)?(?P<p>[^\r\n]+?)"?$')
_RENAME_RE = re.compile(r'(?m)^(?:rename|copy) (?:from|to) (?P<p>[^\r\n]+)$')
_BINARY_RE = re.compile(r'(?m)^Binary files (?:"?a/)?(?P<a>.+?)"? and (?:"?b/)?(?P<b>.+?)"? differ$')


def _paths_in_block(chunk: str) -> list[str]:
    """한 블록이 건드리는 경로를 가능한 모든 출처에서 모아 합집합으로 돌려준다.

    `diff --git` 헤더 한 줄만 믿지 않는다. 공백이 든 경로에서는 a/ 와 b/ 의
    경계가 헤더만으로는 확정되지 않기 때문이다. `--- a/` `+++ b/`,
    `rename from/to`, `Binary files ...` 까지 모아서 하나라도 제외 대상이면
    블록 전체를 버린다.
    """
    found: list[str] = []
    for regex in (_HEADER_RE, _MARKER_RE, _RENAME_RE, _BINARY_RE):
        for m in regex.finditer(chunk):
            for value in m.groupdict().values():
                if not value:
                    continue
                path = _unquote(value.strip())
                if path and path != "/dev/null" and path not in found:
                    found.append(path)
    return found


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
        paths = _paths_in_block(chunk)
        blocks.append((paths or None, chunk))
    return blocks


def _is_excluded(path: str, globs: tuple[str, ...]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(name, g) for g in globs)


def _any_excluded(paths: list[str], globs: tuple[str, ...]) -> bool:
    """a/ 와 b/ 중 한쪽이라도 제외 대상이면 블록 전체를 버린다 (파일 이름 변경 대응)."""
    return any(_is_excluded(p, globs) for p in paths)


# ── key = value 형태의 비밀값 ───────────────────────────────────────
# 정규식 하나로 "키워드가 섞인 키 이름"을 잡으려 하면 중첩 반복이 생겨
# 긴 줄에서 백트래킹이 폭발한다(ReDoS). 그래서 두 단계로 나눈다.
#   1) 단순한 대입 후보를 찾는다 (각 조각이 서로 다른 문자 클래스라 모호성이 없다)
#   2) 키 이름에 비밀 키워드가 들어있는지는 파이썬에서 판정한다
SECRET_KEYWORDS: tuple[str, ...] = (
    "apikey", "api_key", "api-key", "secret", "token", "password", "passwd",
    "pwd", "credential", "authorization", "privatekey", "private_key", "passphrase",
)

# 키 이름은 식별자 경계에서 시작해야 한다. 앵커가 없으면 긴 키 이름의
# 뒤쪽 일부만 매치되어 (password_xxxx...=) 키워드를 놓친다.
# 값 쪽은 공백 전까지 통째로 잡는다. ')' 나 ',' 에서 끊으면
# 비밀 안에 그 문자가 들어 있을 때 뒷부분이 그대로 남는다.
_ASSIGN_RE = re.compile(
    r"""(?x)
    (?<![A-Za-z0-9_.\-])
    (?P<key>[A-Za-z0-9_.\-]+)
    [ \t]*[:=][ \t]*
    (?P<val>"[^"\r\n]{4,}"|'[^'\r\n]{4,}'|[^\s]{6,})
    """
)

# 값이 설정값인지 볼 때 함께 떼어낼 구두점 (JSON·함수 호출 꼬리)
_VALUE_TRIM = "\"'`,;)]}"


def _is_secret_key(key: str) -> bool:
    low = key.lower().replace("-", "_")
    flat = low.replace("_", "")
    return any(k.replace("_", "") in flat for k in SECRET_KEYWORDS)


def _mask_assignments(text: str, _depth: int = 0) -> tuple[str, int]:
    """키 이름이 비밀을 가리키는 대입문의 값만 가린다.

    비밀이 아닌 키를 만나도 그 값을 그냥 통과시키지 않는다. 값 안에 다른
    대입이 숨어 있을 수 있기 때문이다 (`f(host=localhost,password=hunter22)`).
    값은 항상 원본보다 짧으므로 재귀는 끝난다. _depth 는 안전장치다.
    """
    count = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal count
        key, val = m.group("key"), m.group("val")
        whole = m.group(0)
        head = whole[: len(whole) - len(val)]   # "key=" 부분

        if not _is_secret_key(key) or val.strip(_VALUE_TRIM).isdigit():
            # 숫자 값은 설정값일 가능성이 높다 (max_tokens = 1024).
            # 어느 쪽이든 값 안쪽을 한 번 더 들여다본다.
            if _depth >= 5:
                # 여기까지 중첩됐으면 들여다보기를 포기하고 가린다.
                # 통과시키면 안쪽에 남은 비밀을 검사하지 않은 채 내보내게 된다.
                count += 1
                return head + "[MASKED:SECRET]"
            inner, n = _mask_assignments(val, _depth + 1)
            count += n
            return head + inner

        quote = val[0] if val[:1] in ("'", '"') else ""
        count += 1
        return head + f"{quote}[MASKED:SECRET]{quote}"

    return _ASSIGN_RE.sub(repl, text), count


def mask_text(text: str) -> tuple[str, dict[str, int]]:
    """민감정보 패턴을 치환하고 (결과, 패턴별 건수) 를 돌려준다."""
    counts: dict[str, int] = {}
    for name, pattern, repl in MASK_RULES:
        text, n = pattern.subn(repl, text)
        if n:
            counts[name] = counts.get(name, 0) + n
    text, n = _mask_assignments(text)
    if n:
        counts["비밀값 대입문"] = counts.get("비밀값 대입문", 0) + n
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
