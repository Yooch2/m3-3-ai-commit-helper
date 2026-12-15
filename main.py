#!/usr/bin/env python3
"""ai-gitgen — Git 변경 사항으로 커밋 메시지와 PR 초안을 만드는 CLI.

사용 예:
    export AI_API_KEY="YOUR_KEY"
    python main.py commit
    python main.py pr --temperature 0.4
"""

from __future__ import annotations

import argparse
import sys

from aigitgen import convention, git_ctx, polish, prompts, sanitize
from aigitgen.ai_client import (
    AIClient,
    AIKeyMissing,
    AIRequestError,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    GenParams,
)

RULE = "=" * 64


# ── 로그 ───────────────────────────────────────────────────────────
def info(msg: str) -> None:
    print(f"[INFO] {msg}")


def warn(msg: str) -> None:
    print(f"[WARN] {msg}")


def done(msg: str) -> None:
    print(f"[DONE] {msg}")


def error(msg: str) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr)


def block(title: str, body: str) -> None:
    """사용자가 복사해 쓸 수 있도록 결과를 구획으로 감싸 출력한다."""
    print(f"\n{RULE}\n {title}\n{RULE}")
    print(body)
    print(RULE)


# ── 인자 ───────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group("AI API 호출 파라미터")
    g.add_argument("--model", "-model", default=DEFAULT_MODEL,
                   help=f"사용할 모델 (기본: {DEFAULT_MODEL})")
    g.add_argument("--temperature", "-temperature", type=float, default=DEFAULT_TEMPERATURE,
                   help=f"0에 가까울수록 일관되고 보수적인 문장 (기본: {DEFAULT_TEMPERATURE})")
    g.add_argument("--max-tokens", "-max-tokens", type=int, default=DEFAULT_MAX_TOKENS,
                   dest="max_tokens", help=f"생성 응답 최대 토큰 (기본: {DEFAULT_MAX_TOKENS})")
    g.add_argument("--timeout", type=int, default=60, help="응답 대기 초 (기본: 60)")

    s = common.add_argument_group("safe-mode (diff 전송 정책)")
    s.add_argument("--safe-mode", "-safe-mode", dest="safe_mode",
                   action="store_true", default=True,
                   help="민감정보 마스킹 + 전송량 제한 (기본 켜짐)")
    s.add_argument("--no-safe-mode", dest="safe_mode", action="store_false",
                   help="정책을 모두 끄고 diff 원문을 전송한다 (비교 실험용)")
    s.add_argument("--max-files", type=int, default=10,
                   help="전송할 최대 파일 수, 0이면 무제한 (기본: 10)")
    s.add_argument("--max-lines", type=int, default=200,
                   help="전송할 최대 diff 줄 수, 0이면 무제한 (기본: 200)")

    e = common.add_argument_group("맥락과 컨벤션")
    e.add_argument("--why", default=None,
                   help="변경 이유를 한 줄로 직접 넣는다 (프롬프트 품질이 가장 크게 올라간다)")
    e.add_argument("--convention", default=None,
                   help="컨벤션 설정 파일 경로 (기본: 저장소 루트의 .ai-gitgen.json)")
    e.add_argument("--show-prompt", action="store_true",
                   help="AI 에게 보낼 프롬프트를 함께 출력한다")
    e.add_argument("--dry-run", action="store_true",
                   help="API 를 호출하지 않고 프롬프트만 확인한다 (요청 0회, 비용 0원)")

    parser = argparse.ArgumentParser(
        prog="python main.py",
        description="Git 변경 사항 기반 커밋 메시지 / PR 초안 생성기",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("commit", parents=[common], help="커밋 메시지를 생성한다")
    sub.add_parser("pr", parents=[common], help="PR 제목/본문 초안을 생성한다")
    return parser


# ── 공통 준비 흐름 ─────────────────────────────────────────────────
def prepare(args) -> tuple[git_ctx.GitChanges, str, prompts.Convention]:
    """git 수집 → safe-mode 적용 → 컨벤션 적재. 변경이 없으면 종료한다."""
    root = git_ctx.ensure_repo()
    info(f"저장소 루트: {root}")

    changes = git_ctx.collect()
    if changes.is_empty():
        info("변경 사항이 없습니다. 생성하지 않고 종료합니다.")
        raise SystemExit(0)

    info(f"Git status 수집 완료: {len(changes.files)}개 파일 변경 감지")
    info(f"Git diff 수집 완료: {changes.diff_lines}줄")

    if args.safe_mode:
        policy = sanitize.SafetyPolicy(
            mask=True, max_files=args.max_files, max_lines=args.max_lines
        )
    else:
        policy = sanitize.SafetyPolicy.off()
        warn("safe-mode 가 꺼져 있습니다. diff 원문이 그대로 외부 API 로 전송됩니다.")

    diff_text, report = sanitize.sanitize_diff(changes.diff_text, policy)
    for line in report.summary_lines():
        info(f"safe-mode: {line}")

    conv, notes = convention.resolve(root, args.convention)
    for note in notes:
        info(note)
    return changes, diff_text, conv


def call_ai(args, system: str, user: str) -> tuple[str, int]:
    """API 1회 호출. --dry-run 이면 호출하지 않는다."""
    if args.dry_run:
        info("--dry-run: AI API 를 호출하지 않습니다 (요청 0회)")
        raise SystemExit(0)
    client = AIClient(GenParams(
        model=args.model,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
    ))
    info(f"AI API 요청 중... (model={args.model}, temperature={args.temperature}, "
         f"max_tokens={args.max_tokens})")
    raw = client.generate(system, user)
    return raw, client.call_count


def report_out(report: polish.PolishReport) -> None:
    for fix in report.fixes:
        info(f"후처리: {fix}")
    for w in report.warnings:
        warn(f"검토 필요: {w}")


# ── 명령 ───────────────────────────────────────────────────────────
def cmd_commit(args) -> int:
    changes, diff_text, conv = prepare(args)
    system = prompts.commit_system(conv)
    user = prompts.commit_user(changes, diff_text, args.why)
    if args.show_prompt:
        block("Prompt (system)", system)
        block("Prompt (user)", user)

    raw, calls = call_ai(args, system, user)
    draft, report = polish.polish_commit(raw, conv)
    report_out(report)
    done(f"커밋 메시지 생성 완료 (AI API 호출 {calls}회)")

    block("Commit Message", draft.render())
    print("\n그대로 쓰려면:  git commit -F - <<'EOF' ... EOF  또는 위 내용을 복사해 사용하세요.")
    return 0


def cmd_pr(args) -> int:
    changes, diff_text, conv = prepare(args)
    info(f"현재 브랜치: {changes.branch}")
    system = prompts.pr_system(conv)
    user = prompts.pr_user(changes, diff_text, args.why)
    if args.show_prompt:
        block("Prompt (system)", system)
        block("Prompt (user)", user)

    raw, calls = call_ai(args, system, user)
    draft, report = polish.polish_pr(raw, conv)
    report_out(report)
    done(f"PR 초안 생성 완료 (AI API 호출 {calls}회)")

    block("PR Title", draft.title)
    block("PR Body", draft.render_body())
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return cmd_commit(args) if args.command == "commit" else cmd_pr(args)
    except AIKeyMissing as exc:
        error(str(exc))
        return 2
    except (AIRequestError, git_ctx.GitError, convention.ConventionError) as exc:
        error(str(exc))
        return 1
    except KeyboardInterrupt:
        error("사용자가 중단했습니다.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
