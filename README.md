# Self-Study Agent

**WhoamI** · 2026 LangChain Personal Agent Hackathon

A personal study coach built on the LangChain Deep Agents harness.

개인 대화에서 반복해 등장하는 학습 목표와 어려움을 찾고, 그 근거를 직접 확인하며 공부할 방향을 정하는 학습 코치입니다. LangChain Deep Agents가 MCP로 원문과 학습 기록을 읽어 계획을 설계하고 답안을 점검합니다.

1. ChatGPT 내보내기의 사용자 발언과 응답을 구분해 지식그래프를 구성합니다. OWL과 SHACL로 그래프의 관계와 근거 연결을 검사합니다.
2. **WhoAmI**에서 인용 문장을 눌러 포함·제외를 정하고 학습자 소개를 확정합니다.
3. 추천 목표를 고르거나 직접 질문을 입력합니다. 난이도, 날짜, 요일, 하루 최소 학습 시간으로 계획을 세웁니다.
4. 최대 3개 목표를 진행하며 학습 시간·산출물·답안을 기록합니다. 단계별 기준에서 어떤 인용을 근거로 통과하거나 보완했는지 확인합니다.
5. 새 사례로 최종 테스트를 치른 뒤 재학습 또는 다른 목표를 선택합니다. 달성 경험을 WhoAmI에 포함하면 후속 추천에 사용합니다.

## 대화 내보내기

| 서비스 | 받을 파일과 방법 | 이 버전에서 사용 |
| --- | --- | --- |
| ChatGPT | 설정 → 데이터 제어 → 데이터 내보내기를 요청합니다. 이메일에서 ZIP을 받으면 그 안의 `conversations.json` 또는 `conversations-000.json` 등 번호별 파일을 확인합니다. | 원본 ZIP을 그대로 그래프 가져오기에 사용합니다. |
| Gemini | Google Takeout에서 전체 선택을 해제하고 **내 활동**을 선택합니다. ‘여러 형식’에서 HTML을 JSON으로 바꾸고 ‘모든 활동 데이터 포함됨’에서 **Gemini 앱**만 선택합니다. 이메일로 받은 압축을 풀어 `Takeout/내 활동/Gemini 앱/내활동.json`을 보관합니다. | 활동 JSON을 확보하는 단계입니다. 질문과 응답의 역할 및 대화 그룹을 해석하는 그래프 적재는 후속 작업입니다. |
| Claude | 설정 → 개인정보보호 → 내 데이터 → 데이터 내보내기를 요청합니다. 이메일의 일회성 링크로 받은 목록 JSON에 `conversations`가 있으면 그 항목의 다운로드 URL로 대화 파일을 받습니다. 대화가 여러 조각이면 모두 보관합니다. | 대화 JSON을 확보하는 단계입니다. 대화 분기를 보존하는 그래프 적재는 후속 작업입니다. |

개인별 내보내기는 저장소의 `chat_log/` 또는 프로젝트 밖에 보관합니다. Claude manifest와 이메일 링크도 비공개 자료입니다. [작업에 사용한 내보내기 메모](ai_log_collector/dataExportMethod.txt) · [Google Takeout](https://takeout.google.com/)

## 실행기 선택

저장소 최상위에서 실행합니다. Linux 또는 macOS의 Bash, Python 3.12를 실행할 수 있는 `uv`, 프런트엔드용 Node.js 22.12 이상과 npm이 필요합니다. 기본 실행기는 로컬 Qwen4입니다. 설정 변경은 이후의 그래프 추출과 WhoAmI·계획·답안 점검에 적용됩니다. 이미 돌고 있는 추출의 실행기를 바꾸려면 새 상태 디렉터리를 사용하세요.

```bash
./ai_log_collector/study backend status
./ai_log_collector/study backend set local
```

| 선택 | 설정 명령 | 준비할 것 |
| --- | --- | --- |
| 로컬 LLM | `./ai_log_collector/study backend set local --model my-model --base-url http://127.0.0.1:8080/v1` | OpenAI 호환 채팅 서버가 해당 이름으로 실행 중이어야 합니다. 도구 호출과 JSON Schema 응답을 지원해야 합니다. 기본 Qwen4 프리셋은 포트 8035의 `Qwen4-35B-A3B-Q4_K_M`을 사용합니다. |
| Claude Code | `./ai_log_collector/study backend set claude-code` | `claude` 설치 및 로그인 |
| Codex | `./ai_log_collector/study backend set codex` | `codex` 설치 및 로그인 |
| Antigravity CLI | `./ai_log_collector/study backend set antigravity` | `agy` 설치 및 로그인. 표준입출력의 stream-json을 지원하는 버전 |

CLI에서는 `--model`을 생략하면 해당 도구의 기본 모델을 사용합니다. 특정 모델을 기록하려면 `--model`로 지정하세요. 실제 설정은 `ai_log_collector/self-study.toml`에 저장하며, `SELF_STUDY_CONFIG`로 다른 설정 파일을 지정할 수 있습니다. CLI 실행기를 선택하면 **분석할 대화 발췌, 학습 설계 입력, 채점할 답안**이 해당 CLI가 사용하는 모델 서비스로 전달됩니다. 로컬 LLM을 선택하면 추론 요청은 이 기기의 루프백 서버로 갑니다. [설정 예시](ai_log_collector/self-study.example.toml) · [Claude Code CLI](https://code.claude.com/docs/en/cli-reference) · [Codex 비대화형 실행](https://developers.openai.com/codex/noninteractive/) · [Antigravity headless 실행](https://antigravity.google/docs/cli/headless/)

## 내 대화로 시작하기

원본 ChatGPT ZIP을 `chat_log/chatgpt.zip`에 두거나 첫 명령의 파일 경로를 바꾸세요. 아래 명령은 상태를 `data/my-study/`에 생성합니다.

```bash
npm --prefix ai_log_collector/frontend ci
npm --prefix ai_log_collector/frontend run build
./ai_log_collector/study import-chatgpt chat_log/chatgpt.zip --state data/my-study --visualize
./ai_log_collector/study rdf --config data/my-study/graph.toml rdf-export
./ai_log_collector/study coach --state data/my-study directions --serve 4174
```

브라우저에서 **http://127.0.0.1:4174/** 를 열고 WhoAmI 초안을 생성한 뒤 인용을 확인합니다. 추출 중 중단되면 같은 ZIP·실행기·상태 경로로 다시 실행해 완료한 구간을 재사용할 수 있습니다.

## 합성 대화로 전체 흐름 보기

프런트엔드를 빌드하고 실행기를 설정한 뒤 아래 명령을 실행합니다. 두 대화에서 추천 목표와 직접 질문, 재학습과 다른 방향 선택을 재현합니다. `--snapshots`는 로컬 Chrome으로 단계별 PNG·JSON과 목록을 생성합니다. 모델에 따라 답안·판정이 달라질 수 있고, 기대한 분기에 이르지 못하면 해당 시점에서 시연 검증이 중단됩니다.

```bash
./ai_log_collector/study demo --output-parent data --snapshots
```

출력된 디렉터리의 `review/index.html`에서 단계를 바꾸거나 `review/snapshots/index.html`에서 파일명별로 확인할 수 있습니다. [합성 학습 대화 두 건](ai_log_collector/examples/learning_coach/direction_history.json)
