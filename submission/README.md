# Self-Study Agent

**팀 WhoamI · 2026 LangChain Personal Agent Hackathon**

지난 대화에서 학습자가 확인한 목표를 찾아, 가능한 시간에 맞춘 계획과 오늘 풀 점검 과제를 준비합니다. 채점 결과에서 어떤 답안 문장이 기준을 충족했는지 확인하고, 부족한 기준을 다시 연습하거나 다른 방향을 선택할 수 있습니다.

[WhoAmI부터 체험하기](index.html) · [화면 사용 안내와 디자인 기준](UI.md) · [그림이 포함된 작품 설명서 · PDF 10쪽](guide.pdf) · [한국어 내레이션과 자막이 있는 시연 영상 · 2분 10초](demo.mp4) · [실행 기록 11건](evidence/events.json) · [검증한 소스 고정 커밋](https://github.com/MaPhCs/Self-Study-Agent/tree/92e1defd83044a5e96f8e6060253942c111d5e06)

![원문을 읽고 계획을 세워 달성 경험을 다시 반영하는 학습 흐름](figures/agent-flow.svg)

## 사용 전후

공부를 다시 시작할 때마다 이전 질문과 목표를 찾아 설명하던 학습자가, WhoAmI에 포함한 목표와 그때의 원문을 함께 열 수 있습니다. 차트 학습 시연에서는 평일 하루 15분을 입력해 두 단계 계획을 만들었습니다. 별도 영어 일정 시연에서는 예정일이 되자 미제출 과제의 점검 카드가 한 번 열렸고, 학습자가 닫은 뒤에는 같은 카드가 다시 생성되지 않았습니다. 공개 영상과 실행 기록은 합성 대화·답안을 사용한 실제 프로그램 실행입니다.

## 실행 기록 찾아보기

| ID | 살펴볼 판단 | 근거 파일 |
| --- | --- | --- |
| E01–E03 | 대화 발언 인용 → WhoAmI 정정 → 15분 조건으로 계획 | [전체 경로](evidence/journey.json) |
| E04–E07 | 예정일 전 침묵 → 카드 1건 → 중복 억제 → 닫기 후 미발행 | [일정 이벤트와 카드 상태](evidence/calendar.json) |
| E08–E09 | 차트의 오류 인용 → 재학습 → 새 자료 재시험의 두 번 보충과 통과 | [기준별 인용과 최종 선택](evidence/events.json) |
| E10–E11 | 영어 답안의 근거 부족 후 다른 방향 선택, 차트 달성 경험만 다음 추천에 반영 | [학습 이력 RDF](evidence/learning.ttl) |
| 세 회사 입력 | 서비스별 예제에서 사용자 1건·응답 1건 추출, 세 그래프 모두 SHACL 통과 | [파서·모델 연결 검증](evidence/parsers.json) |

![추천 근거에서 원문까지 이어지는 실제 시연 화면](figures/evidence-screen.png)

## Deep Agents가 한 일

WhoAmI 초안에는 MCP `read_profile_evidence`, 학습 계획과 새 시험 설계에는 `read_goal_brief`, 답안 평가에는 `read_attempt`를 사용했습니다. 날짜별 점검, 중복 억제, 원문 인용 대조는 애플리케이션이 수행합니다. 모델이 제안한 달성 경험은 학습자가 포함한 뒤 후속 추천에 반영됩니다.

## 재현과 범위

소스 ZIP을 풀거나 고정 커밋을 복제하고 README를 따르세요. `python study.py init`으로 설정을 만들고 데이터는 서비스별 `chat-log` 폴더에 직접 옮깁니다. `setting.json`의 대화 출처와 모델 연결을 고른 뒤 `parse`, `build`, `serve`를 순서대로 실행합니다. 세 서비스의 합성 예제가 들어 있습니다. 기존 대화 수집·로컬 추론·RDF 자산에 학습자 확인, 학습 설계, 선제 점검, 재학습과 설정 기반 파싱을 연결했습니다. [고정판 설치·실행 안내](https://github.com/MaPhCs/Self-Study-Agent/blob/92e1defd83044a5e96f8e6060253942c111d5e06/README.md)

Linux의 새 복제본에서 공개판 테스트 78개와 프런트엔드 빌드를 확인했습니다. 공개 합성 예제로 OpenAI 호스팅 API와 새 Codex 세션에서 WhoAmI의 인용을 검증했습니다. [모델 연결 기록](evidence/backends.json) Claude Code의 인증된 추론과 Antigravity 실기동, Windows·macOS 네이티브 실행은 미검증입니다. 자유로운 답안의 의미 판단은 모델에 의존합니다. 사람의 실제 학습효과는 별도 측정 대상입니다. [공식 제출 안내](https://aifactory.space/ko/competitions/9326)

## API 학습 코칭

진행 중인 목표에 대해 학습일별 한 번, 또는 사용자가 직접 질문할 때 API 답변을 받을 수 있습니다. 합성 학습 계획으로 OpenAI의 `gpt-6-luna`에서 자동 점검과 직접 질문에 각각 답을 받았고, 새로고침과 중복 재전송에서는 추가 호출이 0건이었습니다. [화면과 설정](UI.md) · [실제 API 코칭 기록](evidence/api-cadence.json)

## 영상과 UI 검증

한국어 영상은 11장면 전체에 Qwen3-TTS CustomVoice의 고정 화자 Sohee를 사용합니다. MP4에서 음성을 다시 추출해 측정한 장면 간 최소 코사인 유사도는 이전 0.764, 수정본 0.962였습니다. 영상에는 WhoAmI 포함 선택과 최종 확인, 추천 목표, 직접 질문 입력 화면이 나옵니다. [음성 검증 기록](evidence/narration.json) · [한국어 자막](captions.ko.vtt)
