"""Git 명령 실행 결과를 프로그램 입력으로 바꾸는 계층.

미션 제약에 따라 수집 범위는 `git status`, `git diff` 로 한정한다.
여기서는 git 을 읽기만 하고, 커밋·푸시 같은 쓰기 명령은 실행하지 않는다.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field


class GitError(RuntimeError):
    """git 명령을 실행할 수 없을 때."""


def _run(args: list[str]) -> str:
    """git 명령 하나를 실행하고 표준출력을 돌려준다."""
    try:
        done = subprocess.run(
            # quotepath 를 끄지 않으면 한글 경로가 "\355\225\234..." 로 와서
            # safe-mode 의 파일 제외 규칙(.env 등)이 경로를 못 알아본다.
            ["git", "-c", "core.quotepath=false", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:  # git 자체가 없는 환경
        raise GitError("git 명령을 찾을 수 없습니다. git 이 설치되어 있는지 확인하세요.") from exc
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip()
        raise GitError(f"git {' '.join(args)} 실패: {detail}")
    return done.stdout


def ensure_repo() -> str:
    """현재 디렉터리가 git 저장소인지 확인하고 저장소 루트를 돌려준다."""
    root = _run(["rev-parse", "--show-toplevel"]).strip()
    if not root:
        raise GitError("git 저장소가 아닙니다. 프로젝트 루트 디렉터리에서 실행하세요.")
    return root


def current_branch() -> str:
    """현재 브랜치 이름. 커밋이 하나도 없으면 git 이 알려주는 기본 이름을 쓴다."""
    name = _run(["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    if name == "HEAD":  # detached
        return "(detached HEAD)"
    return name


@dataclass
class GitChanges:
    """한 번의 실행에서 모은 변경 사항."""

    branch: str
    files: list[str] = field(default_factory=list)       # 변경된 파일 경로
    status_text: str = ""                                 # git status --short 원문
    diff_text: str = ""                                   # git diff 원문 (staged 포함)
    untracked: list[str] = field(default_factory=list)    # diff 에 안 잡히는 새 파일

    @property
    def diff_lines(self) -> int:
        return len(self.diff_text.splitlines()) if self.diff_text else 0

    def is_empty(self) -> bool:
        """커밋할 거리가 아무것도 없는 상태."""
        return not self.files and not self.diff_text


def _parse_status(porcelain: str) -> tuple[list[str], list[str]]:
    """`git status --porcelain` 을 (전체 변경 파일, untracked 파일) 로 나눈다."""
    files: list[str] = []
    untracked: list[str] = []
    for line in porcelain.splitlines():
        if len(line) < 4:
            continue
        code, path = line[:2], line[3:]
        if " -> " in path:  # 이름 변경: "old -> new"
            path = path.split(" -> ", 1)[1]
        path = path.strip('"')
        files.append(path)
        if code == "??":
            untracked.append(path)
    return files, untracked


def collect(include_untracked_names: bool = True) -> GitChanges:
    """git status/diff 를 모아 GitChanges 로 돌려준다.

    diff 는 unstaged 와 staged 를 모두 모은다. `git diff` 만 쓰면
    `git add` 한 변경이 통째로 빠져서, status 에는 파일이 보이는데
    AI 에게는 빈 diff 가 가는 일이 생긴다.
    untracked 파일은 diff 에 애초에 잡히지 않으므로 이름만 넘긴다.
    """
    branch = current_branch()
    status_text = _run(["status", "--short"])
    files, untracked = _parse_status(_run(["status", "--porcelain"]))

    unstaged = _run(["diff"])
    staged = _run(["diff", "--staged"])
    parts = [p for p in (staged, unstaged) if p.strip()]
    diff_text = "\n".join(parts)

    return GitChanges(
        branch=branch,
        files=files,
        status_text=status_text,
        diff_text=diff_text,
        untracked=untracked if include_untracked_names else [],
    )
