# ai-gitgen — AI가 커밋 메시지와 PR 초안을 대신 써주는 CLI

`git status` / `git diff` 결과를 모아 AI API에 넘기고, 커밋 메시지와 Pull Request 초안을
터미널에 출력하는 도구입니다. 대전 코디세이 AI 올인원 본과정 **m3-3** 미션 산출물입니다.

- Python **3.10 이상** (실제로는 3.9.6 / 3.12.14 / 3.14.8 세 버전에서 테스트 통과)
- **외부 라이브러리 0개** — 표준 라이브러리만 사용 (AST로 전수 검사, 아래 「외부 의존성」 참고)
- 터미널 전용. 웹 화면 없음
- 커밋/PR **초안 출력까지만** 합니다. `git commit`, `git push`, GitHub PR 생성은 하지 않습니다

```
$ python main.py commit
[INFO] Git status 수집 완료: 3개 파일 변경 감지
[INFO] Git diff 수집 완료: 37줄
[INFO] safe-mode: 민감정보 마스킹 2건 (이메일 주소 1건, 비밀값 대입문 1건)
[INFO] safe-mode: 정책상 제외한 파일 1개: .env
[DONE] 커밋 메시지 생성 완료 (AI API 호출 1회)

================================================================
 Commit Message
================================================================
refactor(service): 사용자 정보 조회 재시도 로직 추가

- app/service.py 파일의 fetch 함수에 재시도 로직과 로깅을 구현했다
- docs/README.md 파일에 재시도 정책 관련 내용을 추가했다
================================================================
```

---

## 목차

1. [설치 및 실행 방법](#1-설치-및-실행-방법)
2. [환경변수(API Key) 설정](#2-환경변수api-key-설정)
3. [명령과 옵션](#3-명령과-옵션)
4. [출력 예시](#4-출력-예시)
5. [동작 흐름](#5-동작-흐름)
6. [민감정보 대응 — safe-mode](#6-민감정보-대응--safe-mode)
7. [비용과 요청 횟수](#7-비용과-요청-횟수)
8. [출력 형식 검증과 후처리](#8-출력-형식-검증과-후처리)
9. [파라미터가 결과에 주는 영향](#9-파라미터가-결과에-주는-영향)
10. [보너스 과제 3가지](#10-보너스-과제-3가지)
11. [테스트](#11-테스트)
12. [미션 요구사항 ↔ 구현 위치 대조표](#12-미션-요구사항--구현-위치-대조표)
13. [주의사항과 한계](#13-주의사항과-한계)

---

## 1. 설치 및 실행 방법

설치할 패키지가 없습니다. 내려받아서 바로 실행합니다.

```bash
git clone https://github.com/Yooch2/m3-3-ai-commit-helper.git
cd m3-3-ai-commit-helper
python3 --version          # 3.10 이상인지 확인
python3 main.py --help
```

### 다른 프로젝트에서 쓰기

도구는 **실행한 디렉터리의 git 저장소**를 읽습니다. 따라서 한 번 받아두고
작업 중인 프로젝트에서 경로로 호출하면 됩니다.

```bash
cd ~/my-project                                   # git 저장소 루트
python3 ~/m3-3-ai-commit-helper/main.py commit
```

git 저장소가 아닌 곳에서 실행하면 이렇게 끝납니다.

```
[ERROR] git rev-parse --show-toplevel 실패: fatal: not a git repository (or any of the parent directories): .git
```

---

## 2. 환경변수(API Key) 설정

API Key는 **환경변수로만** 읽습니다. 코드 어디에도 키가 하드코딩되어 있지 않습니다.

```bash
export AI_API_KEY="YOUR_KEY"
```

- 키 발급: [Google AI Studio](https://aistudio.google.com/apikey) → API 키 만들기
- 기본 모델은 `gemini-3.5-flash-lite`이며 `--model` 옵션으로 바꿀 수 있습니다
- 셸을 새로 열 때마다 사라지므로, 계속 쓰려면 `~/.zshrc` 등에 넣습니다
- **키를 저장소에 커밋하지 마세요.** 이 저장소의 `.gitignore`는 `.env`, `*.key`를 막아 둡니다

키가 없으면 미션 8절 예시와 같은 형태로 종료합니다. (실제 출력)

```
$ python3 main.py commit
[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다.
     예) export AI_API_KEY="YOUR_KEY"
```

키가 틀렸을 때도 **원인을 그대로 보여줍니다.** (실제 출력)

```
[ERROR] AI API 요청 실패 (HTTP 401): API key not valid. Please pass a valid API key.
     AI_API_KEY 값이 올바른지 확인하세요.
```

모델 이름이 틀렸을 때. (실제 출력)

```
[ERROR] AI API 요청 실패 (HTTP 404): models/gemini-2.5-flash-nonexistent is not found for API
version v1beta, or is not supported for generateContent. ...
     --model 값이 현재 사용 가능한 모델인지 확인하세요.
```

모델 서버가 붐빌 때. (실제로 겪은 출력)

```
[ERROR] AI API 요청 실패 (HTTP 503): This model is currently experiencing high demand.
Spikes in demand are usually temporary. Please try again later.
```

---

## 3. 명령과 옵션

```
python main.py commit [옵션]   # 커밋 메시지 생성
python main.py pr     [옵션]   # PR 제목/본문 초안 생성
```

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--model` | `gemini-3.5-flash-lite` | 사용할 모델 |
| `--temperature` | `0.2` | 0에 가까울수록 일관되고 보수적인 문장 |
| `--max-tokens` | `1024` | 생성 응답의 최대 토큰 |
| `--timeout` | `60` | 응답 대기 초 |
| `--safe-mode` / `--no-safe-mode` | 켜짐 | 민감정보 마스킹 + 전송량 제한 |
| `--max-files` | `10` | 전송할 최대 파일 수 (`0`이면 무제한) |
| `--max-lines` | `200` | 전송할 최대 diff 줄 수 (`0`이면 무제한) |
| `--why "..."` | 없음 | 변경 이유를 직접 한 줄 넣기 |
| `--convention` | `.ai-gitgen.json` 자동 탐색 | 팀 컨벤션 설정 파일 경로 |
| `--show-prompt` | 꺼짐 | AI에게 보낼 프롬프트를 함께 출력 |
| `--dry-run` | 꺼짐 | **API를 호출하지 않고** 프롬프트만 확인 (요청 0회, 비용 0원) |

미션 문서 표기(`-model`, `-temperature`, `-max-tokens`, `-safe-mode`)대로 **하이픈 하나**로 써도
동작하도록 별칭을 함께 등록했습니다.

사용 예시:

```bash
python main.py commit                                  # 기본값으로 커밋 메시지
python main.py commit --why "조회 타임아웃이 잦아서 재시도를 넣었다"
python main.py pr --temperature 0.4 --max-tokens 1500
python main.py commit --dry-run --show-prompt          # 비용 0원으로 프롬프트 점검
python main.py pr --max-files 3 --max-lines 80         # 전송량을 더 줄여서
python main.py commit --convention team.json           # 다른 컨벤션 파일로
```

---

## 4. 출력 예시

아래는 모두 **실제로 실행해 복사한 출력**입니다. 설명을 위해 만든 예시 저장소에서
`app/service.py`에 재시도 로직을 넣고, `docs/README.md`를 고치고, `.env`에 비밀번호를
한 줄 추가한 상태입니다.

### 4-1. `commit`

```
$ python3 main.py commit
[INFO] 저장소 루트: /tmp/demo-repo
[INFO] Git status 수집 완료: 3개 파일 변경 감지
[INFO] Git diff 수집 완료: 37줄
[INFO] safe-mode: 민감정보 마스킹 2건 (이메일 주소 1건, 비밀값 대입문 1건)
[INFO] safe-mode: 정책상 제외한 파일 1개: .env
[INFO] AI API 요청 중... (model=gemini-3.5-flash-lite, temperature=0.2, max_tokens=1024)
[DONE] 커밋 메시지 생성 완료 (AI API 호출 1회)

================================================================
 Commit Message
================================================================
refactor(service): 사용자 정보 조회 재시도 로직 추가

- app/service.py 파일의 fetch 함수에 재시도 로직과 로깅을 구현했다
- docs/README.md 파일에 재시도 정책 관련 내용을 추가했다
- .env 파일의 환경 설정 값을 변경했다
================================================================

그대로 쓰려면:  git commit -F - <<'EOF' ... EOF  또는 위 내용을 복사해 사용하세요.
```

> 본문 세 번째 줄이 `.env`를 언급합니다. **내용은 보내지 않았지만** `git status` 목록에는
> 파일 이름이 남아 있어서 모델이 "설정 파일이 바뀌었다"까지는 알고 쓴 것입니다.
> 이름까지 숨기려면 `--max-files`로 줄이는 대신 status 자체를 거르는 옵션이 필요한데,
> 변경 파일 목록은 미션 4-1절의 필수 수집 항목이라 그대로 두었습니다.

### 4-2. `pr`

```
$ python3 main.py pr
[INFO] 현재 브랜치: main
[INFO] AI API 요청 중... (model=gemini-3.5-flash-lite, temperature=0.2, max_tokens=1024)
[DONE] PR 초안 생성 완료 (AI API 호출 1회)

================================================================
 PR Title
================================================================
refactor(service): 사용자 정보 조회 실패 시 재시도 로직 추가
================================================================

================================================================
 PR Body
================================================================
## Why
- 사용자 정보 조회 실패 시 안정성을 높이기 위한 재시도 로직이 필요했다

## What
- fetch 함수에 재시도 횟수 매개변수와 예외 처리 로직 추가
- 관련 문서(README.md) 업데이트

## How to Test
- `pytest` 명령어를 실행하여 테스트 코드가 통과하는지 확인한다
================================================================
```

> `How to Test`의 `pytest`는 **예시 저장소에 없는 명령**입니다. 모델이 일반적인 파이썬
> 프로젝트를 가정하고 쓴 것으로, 생성 결과를 그대로 믿으면 안 되는 대표적인 예입니다.
> 이런 부분을 사람이 고치라고 출력을 구분선으로 감싸 보여줍니다.

### 4-3. 변경 사항이 없을 때

```
$ python3 main.py commit
[INFO] 저장소 루트: /Users/ych/codyssey/m3-3-ai-commit-helper
[INFO] 변경 사항이 없습니다. 생성하지 않고 종료합니다.
```

API를 호출하기 전에 끝나므로 **요청 0회**입니다.

---

## 5. 동작 흐름

```
git status --short          ┐
git status --porcelain      │  git_ctx.collect()
git diff                    │   → 변경 파일 목록, diff 원문, 브랜치
git diff --staged           ┘
        │
        ▼  변경이 없으면 여기서 종료 (API 호출 0회)
sanitize.sanitize_diff()    → 제외 파일 버리기 → 파일/줄 수 자르기 → 민감정보 마스킹
        │
        ▼
convention.resolve()        → .ai-gitgen.json 이 있으면 팀 규칙 적재
        │
        ▼
prompts.commit_system/user  → [역할·형식] + [팀 컨벤션] + [변경 맥락] + [diff] 순서로 조립
        │
        ▼
ai_client.AIClient.generate()  → REST POST 1회, 호출 횟수 집계
        │
        ▼
polish.polish_commit/pr     → 길이·템플릿 규칙 검증 후 후처리
        │
        ▼
터미널 출력 (구분선으로 구획)
```

`git diff`를 두 번(`--staged` 포함) 부르는 이유: `git diff`만 쓰면 `git add`한 변경이
통째로 빠져서, status에는 파일이 보이는데 AI에게는 빈 diff가 갑니다.
`git_ctx.py`의 `collect()`에 이 내용을 주석으로 남겨 두었습니다.

---

## 6. 민감정보 대응 — safe-mode

`git diff`는 **그대로 외부 API로 나가는 데이터**입니다. 기본값으로 켜져 있는 safe-mode가
두 가지를 합니다. (미션 7절 보안 요구 (A)와 (B)를 **둘 다** 구현)

### (A) 패턴 마스킹

| 가리는 것 | 예 |
|---|---|
| Google / Anthropic / OpenAI / GitHub / Slack API Key | `AIza…`, `sk-ant-…`, `ghp_…`, `xox…` |
| AWS Access Key ID | `AKIA…`, `ASIA…` |
| JWT, Bearer 토큰, PEM 개인키 블록 | `eyJ….….…`, `-----BEGIN … PRIVATE KEY-----` |
| 비밀값 대입문 | `PASSWORD=`, `MY_API_KEY=`, `aws_secret_access_key=` 등 |
| 개인정보 | 이메일, 주민등록번호 형태, 휴대전화번호 |

### (B) 전송량 제한

| 정책 | 기본값 | 옵션 |
|---|---|---|
| 최대 파일 수 | 10개 | `--max-files` |
| 최대 diff 줄 수 | 200줄 | `--max-lines` |
| 통째로 제외하는 파일 | `.env`, `*.pem`, `*.key`, `*.lock`, `*credentials*`, `*secrets*` 등 | `sanitize.DEFAULT_EXCLUDE_GLOBS` |

### 실제 차이 (safe-mode ON / OFF)

`--dry-run`을 쓰면 **API를 부르지 않고** 무엇이 나갈지 확인할 수 있습니다.

```
$ python3 main.py commit --dry-run
[INFO] Git diff 수집 완료: 37줄
[INFO] safe-mode: 민감정보 마스킹 2건 (이메일 주소 1건, 비밀값 대입문 1건)
[INFO] safe-mode: 정책상 제외한 파일 1개: .env
[INFO] --dry-run: AI API 를 호출하지 않습니다 (요청 0회)

$ python3 main.py commit --dry-run --no-safe-mode
[INFO] Git diff 수집 완료: 37줄
[WARN] safe-mode 가 꺼져 있습니다. diff 원문이 그대로 외부 API 로 전송됩니다.
[INFO] --dry-run: AI API 를 호출하지 않습니다 (요청 0회)
```

프롬프트에 실리는 내용 (`--show-prompt`로 확인):

| | safe-mode ON | safe-mode OFF |
|---|---|---|
| `.env` 블록 | **없음** (파일 통째 제외) | `OPENAI_API_KEY=sk-proj-AAAA…`, `DB_PASSWORD=super-secret-value` 그대로 |
| `GOOGLE_API_KEY = "AIzaSyB…"` | `GOOGLE_API_KEY = "[MASKED:SECRET]"` | 키 원문 그대로 |
| `SUPPORT_EMAIL = "support@example.com"` | `SUPPORT_EMAIL = "[MASKED:EMAIL]"` | 주소 그대로 |
| 전송 줄 수 | 30줄 | 37줄 |

### 막히지 않던 우회 경로들

처음 구현한 뒤 스스로 깨뜨려 보면서 **실제로 비밀이 새던 경로 다섯 가지**를 찾아 고쳤습니다.
각각 회귀 테스트가 있습니다 (`tests/test_aigitgen.py`의 `MaskTest`, `PolicyTest`).

| 우회 경로 | 왜 샜는가 | 어떻게 막았는가 |
|---|---|---|
| `MY_API_KEY=…`, `aws_secret_access_key=…` | 정규식이 `\b`로 시작해 `_` 뒤의 키워드를 경계로 못 봄 | 키 이름 판정을 정규식에서 떼어내 파이썬에서 처리 |
| `password_xxx…(70자)=secret` | 키 길이 상한(64자) 때문에 뒤쪽만 매치되어 키워드를 놓침 | 상한 제거 + 식별자 경계 lookbehind |
| `password=ab)cdefghij` | 값을 `)`에서 끊어 뒷부분이 남음 | 값은 공백 전까지 통째로 가림 |
| `f(host=localhost,password=hunter22)` | 비밀이 아닌 키(`host`)의 값이 통째로 먹혀 안쪽이 검사되지 않음 | 비밀이 아닌 키의 값은 **재귀로 다시 검사** |
| `diff --git` 헤더가 깨진 블록 | 경로를 모르면 제외 규칙을 못 걸고 그대로 전송 | **경로를 못 읽으면 블록을 버린다** (fail closed) |
| `.env` → `config/app.py` 이름 변경 | `b/` 경로만 보면 멀쩡해 보임 | `--- a/`, `+++ b/`, `rename from/to`를 모두 모아 **하나라도 걸리면 제외** |

ReDoS도 같이 잡았습니다. 중첩 반복이 있던 초기 정규식은 8,000자 한 줄에 **0.451초**가
걸렸는데, 키 판정을 파이썬으로 옮긴 뒤 **0.001초**입니다 (`test_long_line_is_not_slow`가 회귀를 막습니다).

### 가리지 않는 것 (의도된 통과)

설정값까지 가리면 diff가 망가져 요약 품질이 떨어집니다. 값이 순수 숫자면 통과시킵니다.

```
max_tokens = 1024        → 그대로
token_count = 12345      → 그대로
f(host=localhost,port=8080) → 그대로
```

---

## 7. 비용과 요청 횟수

- **한 번 실행 = AI API 호출 1회.** `commit`도 `pr`도 각각 1회입니다. 검증에 실패해도
  재생성하지 않고 코드로 후처리하므로 호출이 늘지 않습니다 (8절 참고)
- 실행할 때마다 `[DONE] … (AI API 호출 1회)`로 **호출 횟수를 출력**합니다
- 변경 사항이 없으면 API를 부르기 전에 종료 → **0회**
- `--dry-run`은 프롬프트만 만들고 끝 → **0회**
- 전송량이 곧 비용입니다. safe-mode 기본값(10파일 / 200줄)이 입력 토큰의 상한 역할을 합니다
- 큰 변경을 한꺼번에 넘기기보다, 커밋 단위로 쪼개 돌리는 쪽이 싸고 결과도 낫습니다

> 무료 한도를 넘기면 `HTTP 429`가 오고, 메시지에 "잠시 후 다시 실행하세요"가 붙습니다.

---

## 8. 출력 형식 검증과 후처리

미션 5절은 "검증 후 **재생성 또는 후처리 중 택1**"을 요구합니다. **후처리를 골랐습니다.**
재생성은 API를 한 번 더 부르는 일인데, 실제로 어긋나는 건 대부분 글자 수와 섹션 헤더라
코드로 고치는 편이 싸고 확실했습니다.

| 규칙 | 기준 | 어긋났을 때 |
|---|---|---|
| 커밋 제목 | 50자 권장 / 72자 최대 | 50자 초과는 경고, 72자 초과는 자름 |
| 커밋 제목 접두사 | 컨벤션 목록 안 | 경고 |
| 커밋 본문 불릿 | 컨벤션 개수(기본 2~4) | 초과분 잘라냄, 미달은 경고 |
| PR 제목 | 80자 최대 | 자름, `PR Title:` 같은 라벨 제거 |
| PR 본문 | `## Why` / `## What` / `## How to Test` 필수 | 없으면 헤더를 만들어 넣고 자리표시자 삽입 |
| PR 섹션 불릿 | 섹션마다 1개 이상 | 자리표시자 삽입 후 경고 |
| 과장 표현 | 컨벤션 금지어 | 경고 |
| 코드블록 | 모델이 ``` 로 감싼 경우 | 제거 |

실제로 깨진 입력을 넣었을 때. (테스트에서 쓰는 것과 같은 입력)

```
입력:  ```
       wow: 놀라운 기능을 추가했고 … (64자) …
       - 첫 번째 … - 다섯 번째
       ```

[INFO] 후처리: 모델이 감싼 코드블록(```) 표시를 제거했다
[INFO] 후처리: 제목 끝의 마침표를 제거했다
[INFO] 후처리: 본문 불릿이 5개여서 상위 4개만 남겼다
[WARN] 검토 필요: 커밋 제목이 64자다 (권장 50자 이내, 최대 72자)
[WARN] 검토 필요: 제목 접두사 'wow' 가 컨벤션 목록에 없다 (허용: feat, fix, docs, …)
[WARN] 검토 필요: 컨벤션 금지 표현이 포함되었다: 놀라운
```

PR 본문에서 `## How to Test`가 통째로 빠졌을 때:

```
[INFO] 후처리: '## How to Test' 섹션 헤더가 없어 빈 섹션을 채워 넣었다
[WARN] 검토 필요: 'How to Test' 섹션에 불릿이 없어 자리표시자를 넣었다
```

```
## How to Test
- (작성 필요) How to Test 내용을 모델이 채우지 못했다 — 직접 보완할 것
```

섹션 순서도 고정합니다. 모델이 `How to Test`를 먼저 써도 출력은 Why → What → How to Test입니다.

---

## 9. 파라미터가 결과에 주는 영향

같은 diff에 값만 바꿔 실제로 돌려본 결과입니다.

### `--temperature`

| 값 | 생성된 제목 |
|---|---|
| `0.0` | `refactor(service): 사용자 정보 조회 재시도 로직 및 문서 수정` |
| `0.2` (기본, 1회차) | `refactor(service): 사용자 정보 조회 재시도 로직 추가` |
| `0.2` (기본, 2회차) | `refactor(service): 사용자 정보 조회 재시도 로직 추가` |
| `1.5` | `refactor(service): 사용자 조회 재시도 로직 구현` |

**차이가 작았습니다.** 과장하지 않고 적자면, 이 작업에서는 ① diff가 37줄로 짧아 답이
거의 하나로 정해지고 ② system 프롬프트가 형식을 강하게 묶어 두어 흔들릴 여지가 적습니다.
temperature는 "선택지가 여럿일 때 얼마나 흩어질지"를 정하는 값이라, 선택지 자체가 좁으면
올려도 표현이 조금 바뀌는 정도에 그칩니다. 커밋 메시지는 일관성이 중요해 기본값을 **0.2**로
낮게 두었습니다.

한 가지 더 관찰한 것: **`temperature=0.0`이라고 매번 똑같은 문장이 나오지는 않았습니다.**
위 표의 `0.0` 결과는 기본값(0.2)과도 달랐고, 본문 서술도 "추가한다/추가했다"로 오갔습니다.
temperature는 무작위성을 줄일 뿐 0으로 만들지 못하며, 모델 쪽 처리에도 재현되지 않는
부분이 있습니다. 따라서 **같은 입력이면 같은 출력이 나온다고 가정하고 쓰면 안 됩니다.**

### `--max-tokens`

| 값 | 결과 |
|---|---|
| `40` | 제목만 나오고 본문이 1줄로 잘림 → `[WARN] 검토 필요: 본문 불릿이 1개다 (컨벤션 2개 이상)` |
| `120` | 제목 + 불릿 3개 정상 |
| `1024` (기본) | 정상 |

max_tokens는 **품질이 아니라 분량의 상한**입니다. 모자라면 문장이 중간에서 끊기고,
끊긴 응답은 `finishReason: MAX_TOKENS`로 돌아옵니다. 본문이 통째로 비면
`[ERROR] AI 응답 본문이 비어 있습니다 (finishReason: MAX_TOKENS). --max-tokens 값을 늘려 보세요.`
를 띄웁니다. 반대로 크게 잡아도 모델이 알아서 길게 쓰지는 않습니다 — 형식 지시가 길이를
정하기 때문입니다.

---

## 10. 보너스 과제 3가지

미션 5절 보너스는 선택이지만 **세 가지 모두 구현**했습니다.

| 미션이 요구한 것 | 구현 위치 | 확인 명령 |
|---|---|---|
| 보너스 1 — 실제 리포지토리에 PR 1건 완성 | 아래 10-1 (적용 대상·링크) | PR 링크 |
| 보너스 2 — 커밋/PR 템플릿 커스터마이징 | `aigitgen/convention.py`, `.ai-gitgen.example.json`, `--convention` | `python main.py pr --convention .ai-gitgen.example.json` |
| 보너스 3 — 안전 모드 고도화 | `aigitgen/sanitize.py` (`MASK_RULES`, `SafetyPolicy`), `--max-files` / `--max-lines` | `python main.py commit --dry-run --show-prompt` |

### 10-1. 보너스 1 — 실제 리포지토리에 PR 1건

> 배움 포인트(미션 문구): *"이전에 수행했던 미션 GitHub 리포지토리 1개를 선정한다. …
> 본 도구로 커밋 메시지 1회 + PR 초안 1회를 생성해 실제 PR을 작성한다."*

**대상**: [m2-1-allowance-book](https://github.com/Yooch2/m2-1-allowance-book) (m2-1 미션 산출물)
**PR**: <https://github.com/Yooch2/m2-1-allowance-book/pull/1> — +132 / −9, 3개 파일

**변경 내용** (기능 개선): Windows 에서 `fcntl` 이 없어 저장 폴더 락이 통째로 건너뛰어지던 문제를
`msvcrt.locking` 으로 갈라 써서 막았습니다. 그 저장소는 동시 쓰기로 **실제 데이터 손실을
재현한 적이 있는데**(100→99줄, 동시 40건 add 시 id 8건 중복) Unix 쪽만 막혀 있었습니다.
가짜 `msvcrt` 를 끼워 Windows 분기를 검증하는 테스트 4개를 붙여 49 → 53개가 됐습니다.

**이 도구를 어떻게 썼나.** 그 저장소의 커밋 37개를 먼저 훑어 스타일을 뽑았습니다 —
접두사(`feat:`) 없음, 한국어 평서형, 명사형 종결, 부연은 제목 끝 괄호, **본문 없이 제목 한 줄**.
이 도구의 기본값(Conventional Commits)과 정반대라 컨벤션 파일로 적어 `--convention` 으로 넘겼습니다.

```bash
python3 ~/m3-3-ai-commit-helper/main.py commit --convention m2-1-convention.json \
  --why "Windows 에서 fcntl 이 없어 파일 락이 통째로 건너뛰어졌다. ..."
python3 ~/m3-3-ai-commit-helper/main.py pr --convention m2-1-convention.json --why "..."
```

호출은 **커밋 1회 + PR 1회, 합쳐서 2회**입니다.

**생성된 커밋 메시지** (그대로 사용, 실제 커밋 `a31eb5a`):

```
Windows 환경 파일 락 지원 추가 (msvcrt 기반 락 구현 및 테스트)
```

**AI 초안 → 최종 PR 변경점 요약**

1. **PR 제목에서 `msvcrt` 중복을 뺐다.** 초안은 "…를 위한 msvcrt 도입 (msvcrt.locking 적용…)"으로
   같은 단어가 두 번 나왔다. 제목은 한 번 읽고 넘기는 줄이라 군더더기를 덜어냈다.
2. **Why 에 실제 재현 수치를 넣었다.** 초안은 "데이터가 유실될 수 있는 문제"라고 썼는데,
   그 저장소는 이미 손실을 재현해 README 에 적어 뒀다. diff 에 없는 과거 맥락이라
   모델이 알 수 없었던 부분이고, 사람이 넣어야 설득력이 생긴다.
3. **What 에 README 갱신을 추가했다.** 초안은 코드와 테스트만 적었는데 실제 변경은 3개 파일이다.
   `--max-lines 200` 제한으로 diff 227줄 중 201줄만 보냈고, 잘린 뒤쪽이 README 변경분이었다.
4. **How to Test 에 역검증을 넣었다.** 초안의 명령은 맞았지만(실제로 돌려 확인함) "통과한다"만으로는
   약하다. `msvcrt.locking` 호출을 빼면 4개 중 3개가 실패한다는 걸 덧붙였다 —
   그 저장소가 `ConcurrencyTest` 에서 쓰던 방식과 같다.
5. **「한계」 절을 새로 썼다.** Windows 실기 검증을 못 했다는 사실은 초안에 없었다.
   모델은 코드만 보고 "구현했다"까지 쓰지, "검증은 못 했다"를 알 수 없다.
   **이게 사람이 반드시 손봐야 하는 자리**라고 생각한다.

**이 과정에서 도구 버그 2개를 찾아 고쳤습니다.** `types` 가 빈 목록인 컨벤션
(= 접두사를 안 쓰는 팀)에서 ① 제목 전체를 접두사로 오인해 `[WARN]` 을 띄우고
② `body_bullets: [0, 0]` 으로 본문을 안 쓰기로 했는데도 "본문이 비어 있다"고 경고했습니다.
둘 다 자기 기본값(Conventional Commits)만 가정한 탓이었고, 회귀 테스트 3개를 붙여 고쳤습니다
(커밋 `7ccfdbf`). **실제 저장소에 적용해 보지 않았으면 못 찾았을 버그입니다.**

### 10-2. 보너스 2 — 커밋/PR 템플릿 커스터마이징

> 배움 포인트(미션 문구): *"선택한 이전 미션 리포지토리의 기존 커밋/PR 스타일을 분석해
> '팀 컨벤션'을 정의한다. … 도구에 컨벤션을 반영하는 방법을 1개 이상 구현한다.
> (예: `.ai-gitgen.yml` 같은 설정 파일 / `--convention` 옵션 / 프롬프트 템플릿 교체 등)"*

**설정 파일과 `--convention` 옵션 두 가지로** 구현했습니다. 저장소 루트에 `.ai-gitgen.json`이
있으면 자동으로 읽고, `--convention 경로`로 다른 파일을 지정할 수도 있습니다.

미션 예시는 `.ai-gitgen.yml`이지만 **YAML 파서는 표준 라이브러리에 없습니다.** 외부 의존성
0개를 유지하기로 해서 같은 역할의 `.ai-gitgen.json`을 씁니다 (미션 문구도 "`.ai-gitgen.yml`
**같은** 설정 파일").

설정은 프롬프트의 `[팀 컨벤션]` 블록으로 **그대로 들어갑니다.** 즉 파일을 고치면 모델에게
가는 지시문이 바뀝니다.

```json
{
  "name": "codyssey-team",
  "types": ["feat", "fix", "docs", "refactor", "test", "chore"],
  "scope": "required",
  "body_bullets": [3, 5],
  "pr_checklist": [
    "로컬에서 테스트를 실행했다",
    "민감정보가 diff 에 포함되지 않았다",
    "README 를 갱신했다"
  ],
  "banned_words": ["놀라운", "완벽한", "최고의", "혁신적인", "간단히"],
  "extra_rules": ["본문 각 불릿은 '무엇을 왜' 순서로 쓴다"]
}
```

**적용 전/후 비교 (실제 출력).** 같은 diff, 같은 모델, `pr` 명령:

| | 설정 파일 없음 (기본 컨벤션) | `.ai-gitgen.json` 적용 |
|---|---|---|
| 로그 | (컨벤션 줄 없음) | `[INFO] 컨벤션 적용: …/.ai-gitgen.json (name=codyssey-team)` |
| PR 제목 | `refactor(service): 사용자 정보 조회 실패 시 재시도 로직 추가` | `feat(service): 사용자 정보 조회 재시도 로직 추가` |
| How to Test | `` `pytest` 명령어를 실행하여 …`` | `python -m unittest` |
| Checklist | **없음** | `- [ ] 로컬에서 테스트를 실행했다` 외 2개 |

설정의 `pr_checklist`가 본문 맨 끝에 체크리스트로 붙은 것이 가장 눈에 띄는 차이입니다.

잘못된 설정은 실행 전에 걸러냅니다.

```
[ERROR] /path/.ai-gitgen.json: 'scope' 는 required | optional | none 중 하나여야 합니다.
[ERROR] /path/.ai-gitgen.json 의 JSON 형식이 올바르지 않습니다: Expecting property name …
[INFO]  알 수 없는 설정 키를 건너뜀: 헛소리
```

### 10-3. 보너스 3 — 안전 모드 고도화

> 배움 포인트(미션 문구): *"`-safe-mode`에서 마스킹 규칙을 확장하거나(정규표현식 기반),
> diff 전송 제한 정책(파일/줄 기준)을 조정 가능하게 만든다. 제출(증빙): safe-mode
> 정책(숫자 기준 포함) + safe-mode ON/OFF 결과 차이 비교"*

**둘 다** 했습니다. 정규표현식 기반 마스킹 규칙 14종(`MASK_RULES` 13개 패턴 + 키 이름 판정 1종)과,
숫자로 조정 가능한 전송 제한입니다.

**정책의 숫자 기준**

| 항목 | 기본값 | 바꾸는 법 |
|---|---|---|
| 최대 파일 수 | **10개** | `--max-files N` (`0` = 무제한) |
| 최대 diff 줄 수 | **200줄** | `--max-lines N` (`0` = 무제한) |
| 비밀값으로 보는 값의 최소 길이 | 따옴표 안 **4자** / 따옴표 없이 **6자** | `sanitize._ASSIGN_RE` |
| 재귀 재검사 깊이 상한 | **5단** (도달하면 가림) | `_mask_assignments(_depth)` |
| 통째로 제외하는 파일 패턴 | **20개** 글롭 | `DEFAULT_EXCLUDE_GLOBS` |

**ON/OFF 결과 차이**는 6절의 표와 로그를 보세요. 요약하면 같은 37줄 diff에서
ON은 30줄만 나가고 키·이메일이 `[MASKED:…]`로 바뀌며 `.env`가 통째로 빠지는 반면,
OFF는 37줄 전부와 `OPENAI_API_KEY`, `DB_PASSWORD` 원문이 그대로 나갑니다.

줄 수 제한에 걸리면 잘린 사실을 프롬프트 안에도 남깁니다.
모델이 "이 뒤에 더 있다"는 걸 알아야 없는 내용을 지어내지 않습니다.

```
$ python3 main.py commit --dry-run --show-prompt --max-lines 20
... (이하 10줄 생략: safe-mode 줄 수 제한)
```

---

## 11. 테스트

```bash
python3 -m unittest discover -s tests -v
```

```
Ran 55 tests in 0.005s

OK
```

표준 `unittest`만 씁니다. **네트워크 호출은 하지 않습니다** — AI 응답 처리와 HTTP 오류
메시지는 가짜 응답·가짜 `HTTPError`로 검증합니다.

| 묶음 | 개수 | 보는 것 |
|---|---|---|
| `MaskTest` | 10 | 토큰 형식, 개인정보, 접두사 붙은 키, 중첩된 비밀, 오탐, ReDoS 회귀 |
| `PolicyTest` | 7 | 제외 파일, 이름 변경 우회, fail closed, 파일/줄 제한, ON/OFF |
| `PolishCommitTest` | 10 | 코드블록 제거, 제목 길이, 접두사·금지어 경고, 불릿 개수, 접두사 없는 컨벤션 |
| `PolishPRTest` | 5 | 섹션 보충, 불릿 보장, 제목 라벨·길이, 섹션 순서 |
| `PromptTest` | 4 | 컨벤션이 프롬프트에 닿는지, diff가 맨 뒤인지 |
| `ConventionTest` | 8 | 적재, 잘못된 값 거부, 알 수 없는 키, 예시 파일 유효성 |
| `AIClientTest` | 8 | 환경변수 강제, 파라미터 전달, 응답 파싱, HTTP 오류 메시지 |
| `GitStatusTest` | 3 | porcelain 파싱, 이름 변경, 빈 변경 판정 |

**동작 확인한 버전**: Python 3.9.6(macOS 기본), 3.12.14, 3.14.8 — 모두 55개 통과.
미션 요구는 3.10 이상이지만 `from __future__ import annotations` 덕분에 3.9에서도 돌아갑니다.

### 키가 저장소에 없다는 근거

```bash
# 커밋 히스토리 전체에서 실제 키 형식을 찾는다
git log --all -p | grep -cE "AQ\.[A-Za-z0-9_.-]{20,}|AIzaSy[A-Za-z0-9_-]{30,}"
```

```
0
```

소스에서 키 형태 문자열이 나오는 곳은 `tests/test_aigitgen.py` 한 군데뿐이고,
`"h = sk-ant-api03-" + "x" * 30`처럼 **마스킹 규칙을 시험하려고 조립한 가짜 문자열**입니다.
실제 키가 아니며 `aigitgen/`과 `main.py`에는 한 건도 없습니다.

```bash
grep -rn "AIza[A-Za-z0-9_-]\{30\}\|sk-ant-api\|sk-proj-" --include="*.py" aigitgen/ main.py
```

```
(출력 없음)
```

### 외부 의존성

`requirements.txt`가 없습니다. 모든 `import`를 AST로 훑어 표준 라이브러리 밖의 모듈이
있는지 확인합니다.

```bash
python3 -c "
import ast, pathlib, sys
std = set(sys.stdlib_module_names)
ext = set()
for f in pathlib.Path('.').rglob('*.py'):
    if '__pycache__' in str(f): continue
    for n in ast.walk(ast.parse(f.read_text())):
        if isinstance(n, ast.Import):
            for a in n.names: ext.add(a.name.split('.')[0])
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            ext.add(n.module.split('.')[0])
print('표준 외:', sorted(m for m in ext if m not in std and m != 'aigitgen') or '없음')
"
```

```
표준 외: 없음
```

---

## 12. 미션 요구사항 ↔ 구현 위치 대조표

### 4절 기능 요구사항

| 요구사항 | 구현 위치 | 확인 방법 |
|---|---|---|
| 1-1 git 초기화된 루트에서 실행 | `git_ctx.ensure_repo()` | 저장소 밖에서 실행 → `[ERROR] … not a git repository` |
| 1-2 `git status`로 변경 파일 목록 | `git_ctx.collect()`, `_parse_status()` | `[INFO] Git status 수집 완료: N개 파일` |
| 1-3 `git diff`로 diff 텍스트 | `git_ctx.collect()` (unstaged + staged) | `[INFO] Git diff 수집 완료: N줄` |
| 1-4 변경 없으면 메시지 출력 후 종료 | `main.prepare()` | 4-3절 출력 |
| 2-1 API Key는 환경변수, 하드코딩 금지 | `ai_client.read_api_key()` | 아래 「키가 저장소에 없다는 근거」 |
| 2-2 호출 결과가 터미널에 출력 | `main.cmd_commit/cmd_pr` | 4-1, 4-2절 |
| 2-3 실패 시 오류 원인 포함 | `ai_client._http_message()` | 2절의 401 / 404 / 503 출력 |
| 2-4 모델·temperature·max_tokens를 CLI 옵션으로 | `main.build_parser()` | `python main.py commit --help` |
| 3-1 `commit` 명령으로 메시지 생성·출력 | `main.cmd_commit` | 4-1절 |
| 3-2 변경 사항 요약 기반 | `prompts.commit_user()` | `--show-prompt` |
| 3-3 제목 1줄 필수 | `polish.CommitDraft.subject` | 4-1절 |
| 3-4 본문은 선택 | `CommitDraft.bullets` (비어도 동작) | — |
| 3-5 본문에 파일 1~3개 또는 불릿 요약 | `prompts.commit_system()` 지시 | 4-1절 (파일 3개 언급) |
| 3-6 복사해 쓸 수 있게 출력 | `main.block()` 구분선 | 4-1절 |
| 4-1 PR 초안 생성 명령 | `main.cmd_pr` | 4-2절 |
| 4-2 Why/What/How to Test 헤더 필수 | `prompts.PR_SECTIONS`, `polish.polish_pr()` | 8절 (헤더 없을 때 보충) |
| 4-3 각 섹션 최소 1불릿 | `polish.polish_pr()` 자리표시자 | 8절 |
| 4-4 PR 제목 1줄 + 본문 함께 출력 | `main.cmd_pr` | 4-2절 |
| 5-1 커밋 제목 50자 권장 / 72자 최대 | `polish.polish_commit()` | 8절 표 |
| 5-2 PR 제목 80자 최대 | `polish.polish_pr()` | 8절 표 |
| 5-3 PR 본문 헤더·불릿 규칙 | 위 4-2, 4-3과 동일 | 8절 |
| 5-4 구분선/헤더로 구획 | `main.block()` | 4절 전체 |
| 6-1 GitHub에 push | — | 저장소 링크 |
| 6-2 README 필수 항목 | 이 문서 1~7절 | — |

### 7절 제약사항

| 제약 | 지킨 방법 |
|---|---|
| Key는 환경변수로만 | `read_api_key()`가 `os.environ`만 읽음 |
| 1회 실행 시 요청 1~2회 이내 | **1회**. 재생성 없이 후처리 |
| 호출 횟수를 로그에 출력 | `[DONE] … (AI API 호출 1회)` |
| 수집은 `git status`, `git diff`로 제한 | `git_ctx._run()`이 부르는 명령 4가지뿐 |
| 초안 출력까지만 | `git commit`/`push`/PR 생성 코드 없음 |
| 민감정보를 프롬프트에 넣지 않기 | 6절 safe-mode |
| (A) 또는 (B) 중 1개 이상 | **둘 다** 구현 |

### 8절 결과 예시 (출력 형태)

| 미션 예시 | 이 도구의 출력 |
|---|---|
| `[INFO] Git status 수집 완료: 3개 파일 변경 감지` | 같은 형태 (4-1절) |
| `[INFO] Git diff 수집 완료: 128줄` | 같은 형태 |
| `[INFO] AI API 요청 중...` | 파라미터까지 덧붙여 출력 |
| `[DONE] 커밋 메시지 생성 완료` | 호출 횟수까지 덧붙여 출력 |
| `--- Commit Message ---` 구획 | `===` 구분선 + 헤더 |
| `--- PR Title ---` / `--- PR Body ---` | 각각 별도 구획 |
| `[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다.` | 같은 문구 (2절) |
| `[INFO] 변경 사항이 없습니다…` | 같은 형태 (4-3절) |

---

## 13. 주의사항과 한계

- **생성된 문구는 최종 정답이 아닙니다.** 4-2절처럼 없는 명령(`pytest`)을 적어 놓기도 합니다.
  반드시 읽어 보고 고친 뒤 쓰세요
- **safe-mode가 모든 비밀을 잡아내지는 못합니다.** 정규식이 아는 패턴만 가립니다.
  사내 고유 형식의 토큰, 자연어 속 개인정보, 비밀이 든 바이너리는 걸러지지 않습니다.
  `--show-prompt --dry-run`으로 **무엇이 나가는지 직접 확인**하는 습관이 안전합니다
- **마스킹이 닫는 괄호나 따옴표를 함께 먹을 수 있습니다** (`token=abc)def` → `token=[MASKED:SECRET]`).
  비밀이 끊겨 남는 것보다 낫다고 보고 안전 쪽을 택했습니다. diff 가독성이 조금 떨어집니다
- **파일 이름은 `git status`에 남습니다.** `.env` 내용은 안 나가지만 "`.env`가 바뀌었다"는
  사실은 모델이 압니다 (4-1절 참고)
- **git 쓰기 명령은 하지 않습니다.** 커밋·푸시·PR 생성은 사용자가 직접 합니다
- **무료 한도가 있습니다.** 429가 뜨면 잠시 기다리세요. 큰 저장소에서 `--max-files 0
  --max-lines 0`으로 제한을 풀면 입력 토큰이 크게 늘어납니다
- **Windows는 테스트하지 않았습니다.** macOS에서만 확인했습니다
