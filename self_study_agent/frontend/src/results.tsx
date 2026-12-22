import { useState } from "react"
import { Link, useNavigate, useParams } from "react-router"
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  CornerDownRight,
  GitBranch,
  Layers2,
} from "lucide-react"
import {
  replayData,
  actionLabel,
  answerPath,
  caseNames,
  checkNames,
  actionNames,
  stateNames,
  evidenceNode,
  type Answer,
  type Exercise,
} from "./data"

export function Badge({ action, text }: { action: string; text: string }) {
  return (
    <span className={"badge " + action}>
      <i aria-hidden="true" />
      {text}
    </span>
  )
}
export function OrderTable({ orders }: { orders?: Exercise["orders"] }) {
  if (!orders) return null
  return (
    <table className="orders">
      <caption className="sr-only">과제에 주어진 매장별 주문 수량</caption>
      <thead>
        <tr>
          <th>매장</th>
          <th>주문별 판매 수량</th>
        </tr>
      </thead>
      <tbody>
        {Object.entries(orders).map(([name, values]) => (
          <tr key={name}>
            <th>{name}점</th>
            <td>{values.join(" · ")}개</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
function AnswerDetail({ a }: { a: Answer }) {
  const sourceId = evidenceNode(a.source),
    { result } = a
  return (
    <section className="panel detail" aria-label="선택한 답안의 상세">
      <div className="panel-heading">
        <div className="overline">
          <ClipboardList size={14} /> 답안 상세
        </div>
        <span className="mono">{a.task}</span>
      </div>
      <div className="detail-body">
        <div className="detail-title">
          <h3>
            {caseNames[a.session] ?? a.session} · {a.attempt}번째 제출
          </h3>
          <Badge action={result.action} text={actionLabel(result)} />
        </div>
        <details className="fold">
          <summary>
            {a.exercise.stage}회차 제출 과제와 통과 기준
            <ChevronDown size={16} />
          </summary>
          <p>{a.exercise.question}</p>
          <ul>
            {a.exercise.rubric?.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        </details>
        {a.exercise.orders && (
          <p className="original-orders">
            {Object.entries(a.exercise.orders)
              .map(([name, values]) => name + "점 " + values.join(" · ") + "개")
              .join("　/　")}
          </p>
        )}
        <h4>제출한 답안</h4>
        <blockquote>{a.answer}</blockquote>
        <h4>코치의 판단</h4>
        <p>{result.reason}</p>
        <div className="next">
          <div className="overline">
            <CornerDownRight size={15} />
            {result.card ? "다음 학습 카드" : "세션 결과"}
          </div>
          {result.card ? (
            <>
              <strong>{result.card.question}</strong>
              <div className="next-meta">
                {result.card.stage}회차 · {result.card.date} · {result.card.minutes}분
              </div>
              <OrderTable orders={result.card.orders} />
            </>
          ) : (
            <strong>{stateNames[result.status ?? ""] ?? result.reason}</strong>
          )}
        </div>
        <details className="fold">
          <summary>
            판정에 사용한 기록
            <ChevronDown size={16} />
          </summary>
          <p>
            {a.assessment.model} · 계획 {a.revision}판
          </p>
          <p>
            조회 도구 <code>{a.assessment.tools.join(", ") || "없음"}</code>
          </p>
          {result.checks?.map((c) => (
            <div key={c.criterion}>
              <p>
                {c.criterion} · {checkNames[c.status]}
              </p>
              {c.quote && <blockquote>{c.quote}</blockquote>}
            </div>
          ))}
          {a.assessment.denominator_quote && (
            <blockquote>{a.assessment.denominator_quote}</blockquote>
          )}
          <p>
            답안 ID <code>{a.id}</code>
          </p>
        </details>
        <div className="source-foot">
          <span>{sourceId ? "학습 질문의 원문" : "직접 입력한 학습 질문"}</span>
          {sourceId ? (
            <Link to={"/graph/" + sourceId}>
              그래프에서 보기 <ArrowRight size={14} />
            </Link>
          ) : (
            <p>{a.source.quote}</p>
          )}
        </div>
      </div>
    </section>
  )
}
const filters = [
  ["all", "전체"],
  ["advance", "단계 진행"],
  ["clarify", "확인 질문"],
  ["review", "보완 과제"],
]
export function Answers() {
  const data = replayData()
  const { session, id } = useParams(),
    nav = useNavigate()
  const [filter, setFilter] = useState("all")
  const explicit = data.answers.find((a) => a.session === session && a.id === id)
  const group = explicit && filter !== "all" && explicit.result.action !== filter ? "all" : filter
  const rows = data.answers.filter((a) => group === "all" || a.result.action === group)
  const selected = explicit ?? rows[0]
  function switchFilter(value: string) {
    setFilter(value)
    const first = data.answers.find((a) => value === "all" || a.result.action === value)
    nav(first ? answerPath(first) : "/answers", { replace: true })
  }
  return (
    <>
      <div className="hero">
        <div className="hero-copy">
          <span className="overline">학습 질문</span>
          <h2>{data.recommendation.question}</h2>
          <span className="hero-note">합성 대화로 재생한 코칭 기록</span>
        </div>
        <div className="prism" aria-hidden="true" />
      </div>
      <div className="columns">
        <section className="panel list-panel">
          <div className="panel-heading">
            <h3>답안 비교</h3>
            <span className="count">제출 {data.answers.length}건</span>
          </div>
          <div className="filters" aria-label="판정 필터">
            {filters.map(([key, title]) => (
              <button key={key} aria-pressed={group === key} onClick={() => switchFilter(key)}>
                {title}
              </button>
            ))}
          </div>
          <ul className="answer-list">
            {rows.map((a) => (
              <li key={answerPath(a)}>
                <Link
                  to={answerPath(a)}
                  className="answer-row"
                  aria-current={selected === a ? "true" : undefined}
                >
                  <div className="row-meta">
                    <span>
                      {caseNames[a.session] ?? a.session} · 제출 {a.attempt}
                    </span>
                    <Badge action={a.result.action} text={actionLabel(a.result)} />
                  </div>
                  <div className="row-answer">
                    <span>{a.answer}</span>
                    <ChevronRight size={16} />
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          {!rows.length && <p className="empty">해당 판정의 답안이 없습니다.</p>}
        </section>
        {selected && <AnswerDetail key={answerPath(selected)} a={selected} />}
      </div>
    </>
  )
}
const eventTitles: Record<string, string> = {
  recommendation: "학습 질문 추천",
  correct: "첫 답안 채점",
  partial: "결론만 제출",
  wrong: "합계로 비교",
  duplicate: "같은 답안 재전송",
  "stages-passed": "전체 단계 점검 통과",
  completed: "학습 완료",
  supplement: "빠진 설명 보충",
  "another-mistake": "보완 과제 재시도",
  revised: "학습 시간 정정",
  rejected: "계획 거절",
  "early-check": "학습일 전 점검",
  due: "약속한 학습일 도착",
  unanswered: "무응답 재점검",
  "after-rejection": "거절 후 답안 제출",
}
export function Events() {
  const data = replayData()
  const [filter, setFilter] = useState("all")
  const events = data.events.filter((e) => filter === "all" || e.action === filter)
  return (
    <>
      <div className="page-title">
        <span className="overline">
          <Layers2 size={15} /> 시연 기록
        </span>
        <h2>실행 이벤트</h2>
      </div>
      <section className="panel">
        <div className="panel-heading">
          <h3>이벤트 이력</h3>
          <label className="inline">
            표시
            <select value={filter} onChange={(e) => setFilter(e.target.value)}>
              <option value="all">전체</option>
              <option value="silent">추가 카드 없음</option>
              <option value="check-in">일정 확인</option>
            </select>
          </label>
        </div>
        {events.map((e) => (
          <details className="event" key={e.key}>
            <summary>
              <GitBranch size={16} />
              <span>
                {eventTitles[e.key] ??
                  (e.key.endsWith("-plan")
                    ? (caseNames[e.key.slice(0, -5)] ?? e.key) + " 경로 계획"
                    : e.key)}
              </span>
              <Badge
                action={e.action ?? ""}
                text={
                  e.action
                    ? actionLabel({ action: e.action, status: e.status, reason: "", card: null })
                    : (stateNames[e.status ?? ""] ?? "추천")
                }
              />
              <ChevronDown size={15} />
            </summary>
            <div className="event-content">
              {e.reason && <p>{e.reason}</p>}
              {e.question && <p>{e.question}</p>}
              {e.goal && <p>목표 · {e.goal}</p>}
              {e.schedule && (
                <p>
                  {e.schedule.days}일 · 예정 {e.schedule.planned_minutes}분 · 계획 {e.revision}판
                </p>
              )}
              {e.card && (
                <p>
                  <Check size={14} /> {e.card.question}
                </p>
              )}
              <small>기록 ID · {e.key}</small>
            </div>
          </details>
        ))}
      </section>
    </>
  )
}
