"""표준 unittest 만 쓴다. 네트워크 호출은 하지 않는다.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aigitgen import convention, git_ctx, polish, prompts, sanitize  # noqa: E402
from aigitgen.ai_client import (  # noqa: E402
    AIClient,
    AIKeyMissing,
    AIRequestError,
    GenParams,
    read_api_key,
)


# ── safe-mode: 마스킹 ──────────────────────────────────────────────
class MaskTest(unittest.TestCase):
    def assert_masked(self, text: str) -> None:
        out, counts = sanitize.mask_text(text)
        self.assertNotEqual(out, text, f"마스킹되지 않음: {text}")
        self.assertTrue(counts, "건수 집계가 비어 있다")

    def assert_untouched(self, text: str) -> None:
        out, _ = sanitize.mask_text(text)
        self.assertEqual(out, text, f"가리면 안 되는데 가려짐: {text}")

    def test_known_token_formats(self):
        for text in (
            "key = AIza" + "B" * 35,
            "token: ghp_" + "a" * 36,
            "arn = AKIAIOSFODNN7EXAMPLE",
            "h = sk-ant-api03-" + "x" * 30,
            "Authorization: Bearer " + "y" * 40,
            "jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r",
        ):
            with self.subTest(text=text[:24]):
                self.assert_masked(text)

    def test_personal_data(self):
        self.assert_masked("문의: hong@example.com")
        self.assert_masked("주민번호 900101-1234567")
        self.assert_masked("연락처 010-1234-5678")

    def test_assignment_with_affixes(self):
        """키 이름 앞뒤에 접두·접미가 붙어도 잡혀야 한다."""
        for text in (
            "PASSWORD=hunter2",
            "MY_API_KEY = 'abcdef123456'",
            "settings.DATABASE_PASSWORD=supersecret123",
            "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            "clientsecret=zzzzzzzzzz",
            'password = "correct horse battery"',
        ):
            with self.subTest(text=text):
                self.assert_masked(text)

    def test_long_key_name_still_matched(self):
        """키 이름이 아주 길어도 키워드를 놓치지 않아야 한다 (앵커 회귀 방지)."""
        self.assert_masked("password_" + "x" * 60 + "=secret123")
        self.assert_masked("x" * 60 + "_password=secret123")

    def test_value_with_delimiters(self):
        """값 안에 ) , } 가 섞여도 뒷부분이 남으면 안 된다."""
        for text in ("password=ab)cdefghij", "token=abc,defghij", "api_key=xy}zabcdefg"):
            with self.subTest(text=text):
                out, _ = sanitize.mask_text(text)
                self.assertNotIn("cdefghij", out)
                self.assertNotIn("defghij", out)
                self.assertNotIn("zabcdefg", out)

    def test_secret_hidden_behind_harmless_key(self):
        """비밀이 아닌 키의 값 안에 숨은 비밀도 찾아야 한다."""
        for text in ("f(host=localhost,password=hunter22)",
                     'url = "?a=1&token=abcdef123456"',
                     "connect(user=alice,password=hunter22)",
                     "opts(timeout=60,api_key=zzzzzzzzzz)"):
            with self.subTest(text=text):
                out, _ = sanitize.mask_text(text)
                self.assertIn("[MASKED:SECRET]", out)
                for leaked in ("hunter22", "abcdef123456", "zzzzzzzzzz"):
                    self.assertNotIn(leaked, out)

    def test_deep_nesting_fails_closed(self):
        """중첩이 너무 깊어 검사를 포기할 때는 통과가 아니라 마스킹이어야 한다."""
        out, _ = sanitize.mask_text("a=b=c=d=e=f=password=hunter22abc")
        self.assertIn("[MASKED:SECRET]", out)
        self.assertNotIn("hunter22abc", out)

    def test_no_false_positive_on_settings(self):
        """설정값까지 가리면 diff 가 망가져 요약 품질이 떨어진다."""
        for text in ("max_tokens = 1024", "token_count = 12345",
                     "if authorized: pass", "secrets = []", "timeout = 60",
                     "max_tokens: 100000,", '"token": 1024,',
                     "f(host=localhost,port=8080)"):
            with self.subTest(text=text):
                self.assert_untouched(text)

    def test_private_key_block(self):
        pem = ("-----BEGIN RSA PRIVATE KEY-----\n" + "MIIE" * 20
               + "\n-----END RSA PRIVATE KEY-----")
        out, _ = sanitize.mask_text(pem)
        self.assertIn("[MASKED:PRIVATE_KEY]", out)
        self.assertNotIn("MIIE", out)

    def test_long_line_is_not_slow(self):
        """정규식 백트래킹이 폭발하지 않는지 (ReDoS 회귀 방지)."""
        for payload in ("a_" * 4000 + "!", "password_" + "a_" * 3000 + "!"):
            started = time.perf_counter()
            sanitize.mask_text(payload)
            elapsed = time.perf_counter() - started
            self.assertLess(elapsed, 1.0, f"{len(payload)}자 처리에 {elapsed:.2f}초")


# ── safe-mode: 전송 정책 ───────────────────────────────────────────
def _block(path: str, lines: int = 3) -> str:
    body = "".join(f"+line {i}\n" for i in range(lines))
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -0,0 +1,{lines} @@\n{body}")


class PolicyTest(unittest.TestCase):
    def test_excluded_file_is_dropped(self):
        diff = _block("app.py") + _block(".env")
        text, report = sanitize.sanitize_diff(diff, sanitize.SafetyPolicy())
        self.assertIn(".env", report.excluded_files)
        self.assertNotIn("b/.env", text)
        self.assertIn("b/app.py", text)

    def test_rename_cannot_smuggle_excluded_file(self):
        """a/ 쪽이 .env 면 b/ 이름이 멀쩡해도 보내지 않는다."""
        diff = ("diff --git a/.env b/config/app.py\n"
                "rename from .env\nrename to config/app.py\n+KEY=value12345\n")
        text, report = sanitize.sanitize_diff(diff, sanitize.SafetyPolicy())
        self.assertEqual(text, "")
        self.assertTrue(report.excluded_files)

    def test_unparsable_header_fails_closed(self):
        """경로를 못 읽은 블록은 버린다. 모르는 파일을 외부로 보내지 않는다."""
        diff = "diff --git garbage-header\n+SECRET_TOKEN=abcdefgh12345678\n"
        text, report = sanitize.sanitize_diff(diff, sanitize.SafetyPolicy())
        self.assertEqual(text, "")
        self.assertIn("(헤더 해석 실패 블록)", report.excluded_files)

    def test_path_with_space_is_kept(self):
        diff = _block("src/my file.py")
        text, report = sanitize.sanitize_diff(diff, sanitize.SafetyPolicy())
        self.assertIn("my file.py", text)
        self.assertEqual(report.excluded_files, [])

    def test_max_files_limit(self):
        diff = "".join(_block(f"f{i}.py") for i in range(5))
        _, report = sanitize.sanitize_diff(
            diff, sanitize.SafetyPolicy(max_files=2, max_lines=0))
        self.assertEqual(len(report.dropped_files), 3)

    def test_max_lines_limit(self):
        diff = _block("big.py", lines=50)
        text, report = sanitize.sanitize_diff(
            diff, sanitize.SafetyPolicy(max_files=0, max_lines=10))
        self.assertTrue(report.truncated)
        self.assertLessEqual(report.sent_lines, 11)  # 생략 안내 1줄 포함
        self.assertIn("생략", text)

    def test_safe_mode_off_sends_everything(self):
        diff = _block("app.py") + _block(".env")
        text, report = sanitize.sanitize_diff(diff, sanitize.SafetyPolicy.off())
        self.assertIn("b/.env", text)
        self.assertEqual(report.excluded_files, [])
        self.assertEqual(report.masked_total, 0)


# ── 출력 검증·후처리 ───────────────────────────────────────────────
class PolishCommitTest(unittest.TestCase):
    conv = prompts.DEFAULT_CONVENTION

    def test_strips_code_fence(self):
        draft, report = polish.polish_commit("```\nfeat: 기능 추가\n- 내용\n```", self.conv)
        self.assertEqual(draft.subject, "feat: 기능 추가")
        self.assertTrue(any("코드블록" in f for f in report.fixes))

    def test_hard_limit_truncates_subject(self):
        long_subject = "feat: " + "가" * 100
        draft, report = polish.polish_commit(long_subject, self.conv)
        self.assertLessEqual(len(draft.subject), prompts.COMMIT_SUBJECT_HARD)
        self.assertTrue(any("잘랐다" in f for f in report.fixes))

    def test_soft_limit_only_warns(self):
        subject = "feat: " + "가" * 55   # 50 초과 72 이하
        draft, report = polish.polish_commit(subject, self.conv)
        self.assertEqual(draft.subject, subject)
        self.assertTrue(any("권장" in w for w in report.warnings))

    def test_unknown_prefix_warns(self):
        _, report = polish.polish_commit("wow: 뭔가 추가\n- 내용", self.conv)
        self.assertTrue(any("접두사" in w for w in report.warnings))

    def test_banned_word_warns(self):
        _, report = polish.polish_commit("feat: 놀라운 기능 추가\n- 내용", self.conv)
        self.assertTrue(any("금지 표현" in w for w in report.warnings))

    def test_bullet_count_capped(self):
        raw = "feat: 추가\n" + "\n".join(f"- 항목 {i}" for i in range(9))
        draft, report = polish.polish_commit(raw, self.conv)
        self.assertEqual(len(draft.bullets), self.conv.body_bullets[1])
        self.assertTrue(any("상위" in f for f in report.fixes))

    def test_no_prefix_convention_is_not_warned(self):
        """types 가 비어 있으면 접두사를 쓰지 않는 컨벤션이다. 경고하면 안 된다."""
        conv = prompts.Convention(types=(), body_bullets=(0, 0))
        draft, report = polish.polish_commit("restore 명령 구현 (직전 상태 자동 보관)", conv)
        self.assertEqual(draft.subject, "restore 명령 구현 (직전 상태 자동 보관)")
        self.assertEqual(report.warnings, [])

    def test_missing_prefix_is_warned_when_types_exist(self):
        _, report = polish.polish_commit("접두사 없는 제목\n- 내용", self.conv)
        self.assertTrue(any("접두사가 없다" in w for w in report.warnings))

    def test_title_only_convention_drops_body(self):
        """본문 상한이 0이면 본문을 덜어내고, 비었다고 경고하지 않는다."""
        conv = prompts.Convention(types=(), body_bullets=(0, 0))
        draft, report = polish.polish_commit("제목만 쓴다\n- 군더더기\n- 더", conv)
        self.assertEqual(draft.bullets, [])
        self.assertFalse(any("본문이 비어 있다" in w for w in report.warnings))
        self.assertTrue(any("제목 한 줄만" in f for f in report.fixes))

    def test_render_roundtrip(self):
        draft, _ = polish.polish_commit("feat: 추가\n- 하나\n- 둘", self.conv)
        rendered = draft.render()
        self.assertTrue(rendered.startswith("feat: 추가\n\n- 하나"))


class PolishPRTest(unittest.TestCase):
    conv = prompts.DEFAULT_CONVENTION

    def test_missing_section_is_filled(self):
        raw = "feat: 제목\n\n## Why\n- 배경\n"
        draft, report = polish.polish_pr(raw, self.conv)
        body = draft.render_body()
        for name in prompts.PR_SECTIONS:
            self.assertIn(f"## {name}", body)
        self.assertTrue(any("How to Test" in f for f in report.fixes))

    def test_every_section_has_bullet(self):
        draft, _ = polish.polish_pr("제목\n\n## Why\n## What\n## How to Test\n", self.conv)
        for items in draft.sections.values():
            self.assertTrue(items)

    def test_title_label_removed_and_capped(self):
        raw = "PR Title: " + "나" * 120 + "\n\n## Why\n- a\n## What\n- b\n## How to Test\n- c\n"
        draft, report = polish.polish_pr(raw, self.conv)
        self.assertLessEqual(len(draft.title), prompts.PR_TITLE_MAX)
        self.assertFalse(draft.title.startswith("PR Title"))
        self.assertTrue(any("잘랐다" in f for f in report.fixes))

    def test_section_order_is_fixed(self):
        raw = ("제목\n\n## How to Test\n- c\n\n## What\n- b\n\n## Why\n- a\n")
        draft, _ = polish.polish_pr(raw, self.conv)
        body = draft.render_body()
        self.assertLess(body.index("## Why"), body.index("## What"))
        self.assertLess(body.index("## What"), body.index("## How to Test"))

    def test_bare_line_promoted_to_bullet(self):
        raw = "제목\n\n## Why\n불릿 기호 없는 문장\n## What\n- b\n## How to Test\n- c\n"
        draft, _ = polish.polish_pr(raw, self.conv)
        self.assertEqual(draft.sections["Why"], ["불릿 기호 없는 문장"])


# ── 프롬프트 조립 ──────────────────────────────────────────────────
class PromptTest(unittest.TestCase):
    def test_convention_reaches_system_prompt(self):
        conv = prompts.Convention(types=("상추", "당근"), banned_words=("금지어",))
        text = prompts.commit_system(conv)
        self.assertIn("상추", text)
        self.assertIn("금지어", text)

    def test_checklist_only_when_configured(self):
        self.assertNotIn("Checklist", prompts.pr_system(prompts.Convention()))
        with_list = prompts.pr_system(prompts.Convention(pr_checklist=("테스트 실행",)))
        self.assertIn("Checklist", with_list)
        self.assertIn("테스트 실행", with_list)

    def test_diff_is_placed_after_instructions(self):
        """diff 는 길다. 지시문을 밀어내지 않도록 맨 뒤에 와야 한다."""
        changes = git_ctx.GitChanges(branch="main", files=["a.py"], status_text=" M a.py")
        user = prompts.commit_user(changes, "DIFFMARKER", why="이유")
        self.assertLess(user.index("이유"), user.index("DIFFMARKER"))
        self.assertLess(user.index("[git status"), user.index("[git diff]"))

    def test_untracked_files_are_explained(self):
        changes = git_ctx.GitChanges(branch="main", files=["new.py"], untracked=["new.py"])
        user = prompts.commit_user(changes, "")
        self.assertIn("추적하지 않아", user)


# ── 컨벤션 설정 파일 ───────────────────────────────────────────────
class ConventionTest(unittest.TestCase):
    def _write(self, data) -> str:
        tmp = tempfile.mkdtemp()
        path = Path(tmp) / convention.CONFIG_NAME
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return tmp

    def test_default_when_no_file(self):
        conv, notes = convention.resolve(tempfile.mkdtemp())
        self.assertEqual(conv, prompts.DEFAULT_CONVENTION)
        self.assertEqual(notes, [])

    def test_loads_and_overrides(self):
        root = self._write({"name": "team", "types": ["feat"], "body_bullets": [1, 2]})
        conv, notes = convention.resolve(root)
        self.assertEqual(conv.types, ("feat",))
        self.assertEqual(conv.body_bullets, (1, 2))
        self.assertTrue(any("team" in n for n in notes))

    def test_unknown_key_is_reported_not_fatal(self):
        root = self._write({"name": "t", "헛소리": 1})
        _, notes = convention.resolve(root)
        self.assertTrue(any("알 수 없는 설정 키" in n for n in notes))

    def test_bad_types_rejected(self):
        root = self._write({"types": "feat"})
        with self.assertRaises(convention.ConventionError):
            convention.resolve(root)

    def test_bad_scope_rejected(self):
        root = self._write({"scope": "아무거나"})
        with self.assertRaises(convention.ConventionError):
            convention.resolve(root)

    def test_broken_json_message_names_file(self):
        tmp = tempfile.mkdtemp()
        path = Path(tmp) / convention.CONFIG_NAME
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(convention.ConventionError) as ctx:
            convention.resolve(tmp)
        self.assertIn(convention.CONFIG_NAME, str(ctx.exception))

    def test_missing_explicit_path_rejected(self):
        with self.assertRaises(convention.ConventionError):
            convention.resolve(tempfile.mkdtemp(), explicit="/없는/경로.json")

    def test_example_file_is_valid(self):
        """저장소에 든 예시 파일이 실제로 적재되는지."""
        root = Path(__file__).resolve().parent.parent
        conv, notes = convention.resolve(str(root), explicit=str(root / ".ai-gitgen.example.json"))
        self.assertEqual(conv.name, "codyssey-team")
        self.assertTrue(conv.pr_checklist)


# ── AI 클라이언트 (네트워크 없이) ──────────────────────────────────
class AIClientTest(unittest.TestCase):
    def setUp(self):
        self.client = AIClient(GenParams(), api_key="test-key")

    def test_key_must_come_from_env(self):
        import os
        saved = os.environ.pop("AI_API_KEY", None)
        try:
            with self.assertRaises(AIKeyMissing):
                read_api_key()
        finally:
            if saved is not None:
                os.environ["AI_API_KEY"] = saved

    def test_body_carries_parameters(self):
        client = AIClient(GenParams(temperature=0.7, max_tokens=42), api_key="k")
        body = json.loads(client._build_body("sys", "user").decode())
        self.assertEqual(body["generationConfig"]["temperature"], 0.7)
        self.assertEqual(body["generationConfig"]["maxOutputTokens"], 42)
        self.assertEqual(body["contents"][0]["parts"][0]["text"], "user")
        self.assertEqual(body["systemInstruction"]["parts"][0]["text"], "sys")

    def test_extract_text(self):
        data = {"candidates": [{"content": {"parts": [{"text": " 결과 "}]}}]}
        self.assertEqual(AIClient._extract_text(data), "결과")

    def test_blocked_response_raises(self):
        with self.assertRaises(AIRequestError) as ctx:
            AIClient._extract_text({"promptFeedback": {"blockReason": "SAFETY"}})
        self.assertIn("SAFETY", str(ctx.exception))

    def test_max_tokens_finish_gives_hint(self):
        data = {"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]}
        with self.assertRaises(AIRequestError) as ctx:
            AIClient._extract_text(data)
        self.assertIn("--max-tokens", str(ctx.exception))

    def test_http_error_message_includes_cause(self):
        body = json.dumps({"error": {"message": "API key not valid"}}).encode()
        exc = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(body))
        message = AIClient._http_message(exc)
        self.assertIn("401", message)
        self.assertIn("API key not valid", message)
        self.assertIn("AI_API_KEY", message)

    def test_http_404_points_at_model_option(self):
        exc = urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO(b"{}"))
        self.assertIn("--model", AIClient._http_message(exc))

    def test_call_count_starts_at_zero(self):
        self.assertEqual(self.client.call_count, 0)


# ── git status 파싱 ────────────────────────────────────────────────
class GitStatusTest(unittest.TestCase):
    def test_parses_codes_and_renames(self):
        porcelain = (
            " M main.py\n"
            "A  aigitgen/new.py\n"
            "?? untracked.txt\n"
            "R  old.py -> new_name.py\n"
        )
        files, untracked = git_ctx._parse_status(porcelain)
        self.assertEqual(files, ["main.py", "aigitgen/new.py", "untracked.txt", "new_name.py"])
        self.assertEqual(untracked, ["untracked.txt"])

    def test_empty_changes_detected(self):
        self.assertTrue(git_ctx.GitChanges(branch="main").is_empty())
        self.assertFalse(git_ctx.GitChanges(branch="main", files=["a"]).is_empty())

    def test_diff_lines_counts(self):
        changes = git_ctx.GitChanges(branch="main", diff_text="a\nb\nc")
        self.assertEqual(changes.diff_lines, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
