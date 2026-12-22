# Self-Study Agent

**WhoamI** · 2026 LangChain Personal Agent Hackathon

A personal study coach built on the LangChain Deep Agents harness.

[제출 자료 전체 ZIP](submission/Self-Study-Agent-submission.zip) · [WhoAmI·학습 방향 체험 안내](submission/UI.md) · [자료 안내](submission/README.md) · [작품 설명서](submission/guide.pdf) · [시연 영상](submission/demo.mp4)

개인 대화에서 반복해 등장하는 학습 목표와 어려움을 찾고, 그 근거를 직접 확인하며 공부할 방향을 정하는 학습 코치입니다. LangChain Deep Agents가 MCP로 원문과 학습 기록을 읽어 계획을 설계하고 답안을 점검합니다.

1. 선택한 서비스의 내보내기에서 사용자 발언과 응답을 구분해 지식그래프를 구성합니다. OWL과 SHACL로 그래프의 관계와 근거 연결을 검사합니다.
2. **WhoAmI**에서 인용 문장을 눌러 포함·제외를 정하고 학습자 소개를 확정합니다.
3. 추천 목표를 고르거나 직접 질문을 입력합니다. 난이도, 날짜, 요일, 하루 최소 학습 시간으로 계획을 세웁니다.
4. 최대 3개 목표를 진행하며 학습 시간·산출물·답안을 기록합니다. 단계별 기준에서 어떤 인용을 근거로 통과하거나 보완했는지 확인합니다.
5. 새 사례로 최종 테스트를 치른 뒤 재학습 또는 다른 목표를 선택합니다. 달성 경험을 WhoAmI에 포함하면 후속 추천에 사용합니다.

## 1. 설치하고 설정 파일 만들기

저장소를 복제하거나 소스 ZIP을 푼 뒤 **저장소 최상위**에서 실행합니다. Python 3.12, uv, Node.js 22.12 이상과 npm을 준비하세요. Windows PowerShell, macOS, Linux에서 같은 Python 명령을 사용합니다. Windows에서 Python 실행기가 `py`이면 `python`을 `py -3.12`로 바꿔 실행하세요.

```shell
python study.py init
npm --prefix ai_log_collector/frontend ci
npm --prefix ai_log_collector/frontend run build
```

초기화하면 루트에 개인용 `setting.json`과 `chat-log/chatgpt/`, `chat-log/claude/`, `chat-log/gemini/`가 생깁니다. 다시 초기화해도 작성한 설정과 원본은 보존됩니다. 설정 파일 경로를 바꾸려면 `python study.py --settings <경로> init`을 사용하세요. 데이터와 상태의 상대 경로는 그 파일이 있는 폴더에서 해석합니다. uv를 설치하기 어려운 환경에서는 Python 3.12 가상환경에 `python -m pip install -r ai_log_collector/examples/personal_ontology/rehearsal-requirements.txt -r ai_log_collector/requirements.txt`로 의존성을 설치할 수 있습니다.

## 2. 서비스에서 내려받고 직접 옮기기

| 대화 출처 | 내보내는 방법 | 직접 옮길 곳 |
| --- | --- | --- |
| ChatGPT | 설정 → 데이터 제어 → 데이터 내보내기. 메일로 받은 ZIP, 또는 그 안의 `conversations.json`·`conversations-000.json` 등 번호별 JSON을 사용합니다. | `chat-log/chatgpt/` |
| Claude | 설정 → 개인정보보호 → 내 데이터 → 데이터 내보내기. 메일의 일회성 링크로 내보내기 목록을 받았다면, 목록의 `conversations` URL에서 대화 ZIP을 내려받습니다. 분할 ZIP 또는 풀어낸 대화 JSON을 옮깁니다. | `chat-log/claude/` |
| Gemini | Google Takeout에서 전체 선택 해제 → **내 활동** → ‘여러 형식’에서 JSON → ‘모든 활동 데이터 포함됨’에서 **Gemini 앱**만 선택합니다. 메일로 받은 Takeout ZIP 또는 `Takeout/내 활동/Gemini 앱/내활동.json`을 옮깁니다. | `chat-log/gemini/` |

같은 내보내기는 ZIP과 압축 해제본 중 한 형식으로 준비하세요. 파일명이 다르거나 여러 자료 중 한 건만 읽으려면 `source.file`에 해당 서비스 폴더 기준 파일명을 입력합니다. `source.file`이 비어 있으면 그 폴더에서 인식 가능한 이름을 찾습니다. 원본 로그, 다운로드 링크, 모델 가중치, API 키와 생성 상태는 Git에서 제외됩니다. [작성자가 확인한 내보내기 메모](ai_log_collector/dataExportMethod.txt) · [Google Takeout](https://takeout.google.com/)

## 3. setting.json에서 대화 출처와 실행 방식 고르기

| 설정 | 입력할 값 |
| --- | --- |
| `source.provider` | 원본을 내보낸 서비스. `chatgpt`, `claude`, `gemini` 중 하나. |
| `source.chat_log` / `source.file` | 기본 입력 폴더 `chat-log`와 서비스 폴더 안의 선택 파일. |
| `inference.mode` | `local`, `code-agent`, `api` 중 하나. 아래 같은 이름의 설정 묶음이 적용됩니다. |
| `inference.local` | 로컬 OpenAI 호환 서버의 `base_url`과 서버가 제공하는 `model`. 도구 호출과 JSON Schema 응답을 지원해야 합니다. 기본값은 포트 8035의 Qwen4입니다. 다른 기기에서는 자신이 띄운 서버 주소와 모델 이름을 입력하세요. |
| `inference.code-agent` | `provider`에 `claude-code`, `codex`, `antigravity` 중 하나를 입력합니다. 해당 CLI(`claude`, `codex`, `agy`)를 설치하고 로그인하세요. `model`을 비워두면 CLI 기본 모델을 사용합니다. |
| `inference.api` | OpenAI 호환 Chat Completions의 `base_url`, 계정에서 사용할 수 있는 `model`, 키를 담은 **환경변수 이름** `api_key_env`를 입력합니다. 예시 설정은 실기동으로 확인한 저가 모델 `gpt-6-luna`를 지정합니다. 외부 연결은 HTTPS를 사용합니다. |
| `state_dir` / `server.port` | 기본 상태 폴더 `data` 아래에 출처별 그래프를 만들고, 기본 포트 4174에서 로컬 코치를 엽니다. |

예를 들어 **Claude 대화를 Codex로 분석**하려면 `source.provider`를 `claude`, `inference.mode`를 `code-agent`, `inference.code-agent.provider`를 `codex`로 지정하세요. **Gemini 대화를 API로 분석**하려면 `source.provider`를 `gemini`, `inference.mode`를 `api`로 바꾸고 API 주소와 모델명을 채우세요. 키 값은 운영체제의 환경변수에 저장합니다. `status`에는 키 설정 여부만 표시됩니다. CLI나 외부 API를 고르면 분석할 대화 발췌·학습 조건·채점 답안이 선택한 서비스로 전달됩니다. [전체 JSON 예시](setting.example.json) · [Claude Code CLI](https://code.claude.com/docs/en/cli-reference) · [Codex 비대화형 실행](https://developers.openai.com/codex/noninteractive/) · [Antigravity headless](https://antigravity.google/docs/cli/headless/)

### API 코칭 주기

`inference.api.cadence`가 `daily_and_on_request`이면 서버가 실행되는 동안 한국 날짜 기준으로 **합의한 학습일에 한 번** 그날의 목표를 묶어 API에 보냅니다. `on_request`이면 직접 요청한 코칭만 생성합니다. 이전 설정에서 이 항목을 생략한 경우도 직접 요청 모드입니다. 진행 중인 목표가 있어야 코칭을 받을 수 있습니다. **오늘의 API 코칭**에서 질문을 보내고 과제·최근 학습 로그를 근거로 한 답을 확인하세요. 새로고침은 저장된 응답을 읽고, 같은 요청 번호는 재사용합니다. 통신 실패로 결과가 불확실한 요청은 자동 재전송하지 않습니다. 그래프 구축, 계획 설계, 채점처럼 사용자가 시작한 기존 작업은 각각 필요한 모델을 호출합니다.

## 4. 입력 확인 → 그래프 구축 → 코칭 시작

```shell
python study.py status
python study.py parse
python study.py build
python study.py serve
```

`parse`는 모델 호출 없이 대화·발화자 수와 건너뛴 항목을 보여 줍니다. `build`는 선택한 모델로 추출한 뒤 RDF·SHACL을 발행합니다. 브라우저에서 **http://127.0.0.1:4174/** 를 열어 WhoAmI 초안을 확인하세요. 다른 원본이나 추출 모델로 새로 만들 때는 `state_dir`을 새 폴더명으로 바꾸면 두 판을 보관할 수 있습니다.

ChatGPT는 현재 선택된 대화 가지를 읽습니다. Claude의 선택 가지가 불명확하면 갈라지기 전 공통 부분까지 사용하고 제외한 수를 보고합니다. Gemini는 한국어·영어 질문 활동을 대화 링크로 묶습니다. 역할은 활동 형식에서 추정하므로 원문 주소와 추정 표식을 보존하며, 복수 답변 HTML이나 대화에 연결할 수 없는 활동은 제외합니다.

## 합성 데이터로 검증하기

[서비스별 합성 JSON 세 건](ai_log_collector/examples/exports) 중 하나를 해당 `chat-log` 폴더에 직접 복사하고, 예를 들어 `source.provider = "claude"`, `source.file = "demo-claude.json"`으로 정한 뒤 `parse`를 실행하세요. 세 예제 모두 사용자 발언 1건과 응답 1건입니다.

`python study.py demo --snapshots`는 별도의 합성 ChatGPT 대화로 계획·시험·후속 선택까지 재생합니다. 출력한 폴더의 `review/index.html`을 열면 WhoAmI를 확정하고, 추천 학습 목표와 직접 질문 중 하나를 골라 설계 조건을 입력할 수 있습니다. 왼쪽 메뉴에서 전체 학습 시연을 열거나 `review/snapshots/`에서 단계별 PNG·JSON을 확인하세요. 화면 캡처에는 Chrome 또는 Chromium이 필요합니다. 자동으로 찾지 못하면 `SELF_STUDY_CHROME`에 실행 파일 경로를 지정하세요. 모델에 따라 답안·판정이 달라질 수 있어 기대한 결과를 검증하지 못하면 시연이 중단됩니다. [전체 시연 입력](ai_log_collector/examples/learning_coach/direction_history.json)
