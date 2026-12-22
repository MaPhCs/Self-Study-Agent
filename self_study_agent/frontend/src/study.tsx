import { useEffect, useRef, useState, type FormEvent } from "react"
import { ArrowLeft, ArrowRight, BookOpen, ChevronRight } from "lucide-react"
import { Link, useParams } from "react-router"
import {
  actionLabel,
  checkNames,
  evidenceNode,
  stateNames,
  type Answer,
  type Exercise,
  type Source,
} from "./data"
import { OrderTable } from "./results"
import { Button } from "./ui/button"
import { FinalExam, type FinalExamState } from "./final-exam"
import { PracticeNote, StudyJournal, type DesignItem, type Journal } from "./journal"
import { CalendarFields, type StudyCalendar } from "./calendar"

import { offlineRequest, offlineSeed } from "./offline"

export const localPlans = document.getElementById("root")?.dataset.localPlans === "enabled"
export type ScheduleInput = { first: string; last: string; minutes: string }
type PlanRow = { session: string; question: string; title?: string; status: string }
export type StudyPlan = PlanRow & {
  revision: number
  journal: Journal
  final?: FinalExamState | null
  capacity?: { active: number; limit: number }
  goal: string
  source: Source
  design?: {
    answers: { outcome: string; success: string; starting_point: string }
    difficulty: string
    calendar: StudyCalendar
    profile_revision: number
    profile_items: DesignItem[]
    rationale: string
    model: string
    tools: string[]
  }
  diagnostic_exercise?: { prompt: string; rubric: string[] }
  diagnosis?: {
    event: string
    exercise: { prompt: string; rubric: string[] }
    answer: string
    checks: { criterion: string; status: string; quote: string }[]
    reason: string
    model: string
    tools: string[]
  }
  diagnosis_applied?: boolean
  pacing: {
    stages: {
      stage: number
      planned_minutes: number
      actual_minutes: number | null
      report_revision: number | null
    }[]
    proposal: { from_minutes: number; minutes: number; reason: string } | null
    note?: string
    last_change?: { reason: string; revision: number }
  }
  suggested_schedule?: StudyPlan["schedule"]
  schedule: {
    days: number
    planned_minutes: number
    basis: string
    sessions: {
      date: string
      title?: string
      method?: string
      study_days?: { date: string; minutes: number }[]
      minutes: number
      prompt: string
      orders?: Exercise["orders"]
      rubric: string[]
      activities: { activity: string; minutes: number }[]
    }[]
  }
  card: (Exercise & { task_id: string }) | null
  history: Answer[]
  notice?: string
}

export function ScheduleFields({
  value,
  onChange,
}: {
  value: ScheduleInput
  onChange: (s: ScheduleInput) => void
}) {
  const update = (key: keyof ScheduleInput, next: string) => onChange({ ...value, [key]: next })
  return (
    <div className="dates">
      <label>
        첫 학습일
        <input
          type="date"
          required
          value={value.first}
          onChange={(e) => update("first", e.target.value)}
        />
      </label>
      <label>
        두 번째 학습일
        <input
          type="date"
          required
          min={value.first}
          value={value.last}
          onChange={(e) => update("last", e.target.value)}
        />
      </label>
      <label>
        회당 시간(분)
        <input
          type="number"
          required
          min={1}
          max={1440}
          value={value.minutes}
          onChange={(e) => update("minutes", e.target.value)}
        />
      </label>
    </div>
  )
}

export async function request<T>(url: string, body?: object): Promise<T> {
  if (offlineSeed) return offlineRequest(url, body) as T
  const response = await fetch(
    url,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : { headers: { "X-Coach-View": "personal" } },
  )
  const result = await response.json()
  if (!response.ok) throw new Error(result.error || "계획을 불러오지 못했습니다.")
  return result
}

export function usePlanResource<T>(url: string) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState("")
  const [version, setVersion] = useState(0)
  useEffect(() => {
    let active = true
    setError("")
    request<T>(url)
      .then((value) => {
        if (active) setData(value)
      })
      .catch((e) => {
        if (active) setError(e.message)
      })
    return () => {
      active = false
    }
  }, [url, version])
  return { data, setData, error, reload: () => setVersion((v) => v + 1) }
}

export function Retry({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div role="alert" className="study-error">
      {message}{" "}
      <Button variant="outline" onClick={retry}>
        다시 불러오기
      </Button>
    </div>
  )
}

function PlanList() {
  const {
    data: overview,
    error,
    reload,
  } = usePlanResource<{ plans: PlanRow[]; limit: number }>("/study-overview")
  const data = overview?.plans
  const groups = [
    { label: "진행 중인 목표", rows: data?.filter((p) => ["active", "final"].includes(p.status)) },
    { label: "시작 전 초안", rows: data?.filter((p) => p.status === "draft") },
    {
      label: "지난 학습",
      rows: data?.filter((p) => p.status === "completed" || p.status === "rejected"),
    },
  ]
  return (
    <section className="panel">
      <div className="panel-heading">
        <h2>저장한 학습 계획</h2>
        {overview && (
          <span className="count">
            진행 중 {overview.plans.filter((p) => ["active", "final"].includes(p.status)).length} /{" "}
            {overview.limit}개
          </span>
        )}
      </div>
      {error ? (
        <Retry message={error} retry={reload} />
      ) : !data ? (
        <p className="empty">계획을 불러오는 중…</p>
      ) : data.length ? (
        groups.map(({ label, rows }) =>
          rows?.length ? (
            <section key={label}>
              <div className="panel-heading">
                <h3>{label}</h3>
                <span className="count">{rows.length}개</span>
              </div>
              <ul className="answer-list">
                {rows.map((p) => (
                  <li key={p.session}>
                    <Link className="answer-row" to={"/study/" + p.session}>
                      <div className="row-meta">{stateNames[p.status]}</div>
                      <div className="row-answer">
                        <strong>{p.title || p.question}</strong>
                        <ChevronRight size={16} />
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          ) : null,
        )
      ) : (
        <div className="detail-body">
          <p>아직 저장한 계획이 없습니다. 공부하고 싶은 질문을 고르고 학습일을 정해 보세요.</p>
          <Link className="study-link" to="/directions">
            추천 학습 질문 보기 <ArrowRight size={15} />
          </Link>
        </div>
      )}
    </section>
  )
}

function Feedback({ row }: { row: Answer }) {
  const checks = row.result.checks
  const resource = (path: string) =>
    "/rdf.html#" + encodeURIComponent("urn:personal-kg:study:" + row.session + "/" + path)
  return (
    <div className="detail-body feedback">
      <h4>제출 당시 과제</h4>
      <p>{row.exercise.question}</p>
      <OrderTable orders={row.exercise.orders} />
      <h4>제출한 답안</h4>
      <blockquote>{row.answer}</blockquote>
      <h4>코치의 판단</h4>
      <p>{row.result.reason}</p>
      {checks ? (
        <ul className="criteria">
          {checks.map((c) => (
            <li key={c.criterion}>
              <strong>{checkNames[c.status]}</strong> · {c.criterion}
              {c.quote && <blockquote>{c.quote}</blockquote>}
            </li>
          ))}
        </ul>
      ) : (
        <>
          <ul className="criteria">
            {row.exercise.rubric?.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
          {row.assessment.denominator_quote &&
            row.answer.includes(row.assessment.denominator_quote) && (
              <blockquote>{row.assessment.denominator_quote}</blockquote>
            )}
        </>
      )}
      <div className="study-buttons">
        <a className="study-link" href={resource("assessment/" + row.id)}>
          판정 근거를 RDF에서 보기
        </a>
        {row.result.card?.task_id && (
          <a className="study-link" href={resource("task/" + row.result.card.task_id)}>
            다음 과제에서 근거 따라가기
          </a>
        )}
      </div>
      <small>
        계획 {row.revision}판 · {row.assessment.model} · {row.assessment.tools.join(", ")}
      </small>
    </div>
  )
}

type Change = (action: string, body: object) => Promise<boolean>

function EntryDiagnostic({
  plan,
  pending,
  change,
}: {
  plan: StudyPlan
  pending: boolean
  change: Change
}) {
  const [text, setText] = useState("")
  const id = useRef({ text: "", id: "" })
  const { diagnosis, diagnostic_exercise: exercise, suggested_schedule: proposed } = plan
  function submit(e: FormEvent) {
    e.preventDefault()
    if (pending || !text.trim()) return
    if (id.current.text !== text) id.current = { text, id: crypto.randomUUID() }
    void change("diagnose", { revision: plan.revision, event: id.current.id, text })
  }
  if (!exercise && !diagnosis) return null
  return (
    <section className="panel detail" aria-label="시작 전 진단">
      <div className="panel-heading">
        <h3>시작 전 진단</h3>
      </div>
      <div className="detail-body">
        {exercise && !diagnosis && (
          <p>
            한 문제를 풀면 첫 과제와 권장 시간을 확인할 수 있습니다. 바로 계획을 채택해도 됩니다.
          </p>
        )}
        {diagnosis && (
          <>
            <p role="status">{diagnosis.reason}</p>
            <details className="fold">
              <summary>진단 답안과 기준별 근거</summary>
              <p>{diagnosis.exercise.prompt}</p>
              <blockquote>{diagnosis.answer}</blockquote>
              <ul>
                {diagnosis.checks.map((c) => (
                  <li key={c.criterion}>
                    <strong>{checkNames[c.status]}</strong> · {c.criterion}
                    {c.quote && <blockquote>{c.quote}</blockquote>}
                  </li>
                ))}
              </ul>
              <p>
                {diagnosis.model} · {diagnosis.tools.join(", ")}
              </p>
              <a
                className="study-link"
                href={
                  "/rdf.html#" +
                  encodeURIComponent(
                    "urn:personal-kg:study:" + plan.session + "/diagnosis/" + diagnosis.event,
                  )
                }
              >
                그래프에서 진단 근거 보기
              </a>
            </details>
            {plan.diagnosis_applied !== undefined && (
              <p>
                {plan.diagnosis_applied
                  ? "진단 권장안으로 시작했습니다."
                  : "기존 초안으로 시작했습니다."}
              </p>
            )}
          </>
        )}
        {proposed && (
          <div className="next">
            <h4>첫 회차 권장안</h4>
            <p>
              기존 {plan.schedule.sessions[0].minutes}분 → 권장 {proposed.sessions[0].minutes}분 ·
              두 회차 합계 {proposed.planned_minutes}분
            </p>
            <p>{proposed.basis}</p>
            <p>{proposed.sessions[0].prompt}</p>
            <OrderTable orders={proposed.sessions[0].orders} />
            <ul>
              {proposed.sessions[0].activities.map((a) => (
                <li key={a.activity}>
                  {a.activity} · {a.minutes}분
                </li>
              ))}
            </ul>
            <Button
              className="primary-action"
              disabled={pending || (!!plan.capacity && plan.capacity.active >= plan.capacity.limit)}
              onClick={() =>
                void change("accept", { revision: plan.revision, use_diagnosis: true })
              }
            >
              진단 권장안으로 시작하기
            </Button>
          </div>
        )}
        {exercise && (
          <details className="fold">
            <summary>{diagnosis ? "진단 다시 풀기" : "짧은 진단 풀기"}</summary>
            <form className="study-answer" onSubmit={submit}>
              <label htmlFor="diagnostic-answer">{exercise.prompt}</label>
              <ul>
                {exercise.rubric.map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
              <textarea
                id="diagnostic-answer"
                required
                rows={3}
                maxLength={8000}
                disabled={pending}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
              <Button type="submit" disabled={pending || !text.trim()}>
                진단 답안 제출
              </Button>
            </form>
          </details>
        )}
      </div>
    </section>
  )
}

function StageTimes({
  plan,
  pending,
  change,
}: {
  plan: StudyPlan
  pending: boolean
  change: Change
}) {
  const { stages, proposal, last_change: lastChange, note } = plan.pacing
  if (!stages.length) return null
  const rdf = (path: string) =>
    "/rdf.html#" + encodeURIComponent("urn:personal-kg:study:" + plan.session + "/" + path)
  return (
    <section className="panel detail" aria-label="실제 학습 시간">
      <div className="panel-heading">
        <h3>실제 학습 시간</h3>
      </div>
      <div className="detail-body">
        <p>
          보완하거나 다시 푼 시간을 포함해, 마친 회차에 쓴 총 시간을 기록하세요. 이 값은 일정 조정에
          쓰이며 학습 로그 합계와 별도로 관리됩니다.
        </p>
        {stages.map((row) => (
          <form
            className="study-answer"
            key={row.stage + "/" + row.report_revision}
            onSubmit={(e) => {
              e.preventDefault()
              const minutes = Number(new FormData(e.currentTarget).get("minutes"))
              void change("report-time", { stage: row.stage, minutes, revision: plan.revision })
            }}
          >
            <strong>
              {row.stage}회차 · 예정 {row.planned_minutes}분 ·{" "}
              {row.actual_minutes === null ? "미기록" : "직접 기록 " + row.actual_minutes + "분"}
            </strong>
            <label htmlFor={"actual-minutes-" + row.stage}>{row.stage}회차에 쓴 시간(분)</label>
            <input
              name="minutes"
              id={"actual-minutes-" + row.stage}
              type="number"
              min={1}
              step={1}
              required
              defaultValue={row.actual_minutes ?? ""}
              disabled={pending}
            />
            <div className="study-buttons">
              <Button type="submit" variant="outline" disabled={pending}>
                {row.actual_minutes === null ? "시간 기록" : "시간 수정"}
              </Button>
              {row.report_revision !== null && (
                <a className="study-link" href={rdf("time/" + row.report_revision)}>
                  그래프에서 시간 기록 보기
                </a>
              )}
            </div>
          </form>
        ))}
        {proposal && (
          <div className="next" role="status">
            <h4>
              둘째 회차 제안 · {proposal.from_minutes}분 → {proposal.minutes}분
            </h4>
            <p>{proposal.reason}</p>
            <Button
              disabled={pending}
              onClick={() => void change("apply-pacing", { revision: plan.revision })}
            >
              둘째 회차에 적용
            </Button>
          </div>
        )}
        {note && <p>{note}</p>}
        {lastChange && (
          <p>
            최근 적용한 조정 · {lastChange.reason}{" "}
            <a className="study-link" href={rdf("pacing/" + lastChange.revision)}>
              조정 근거 보기
            </a>
          </p>
        )}
      </div>
    </section>
  )
}

function StudyActions({
  plan,
  pending,
  change,
}: {
  plan: StudyPlan
  pending: boolean
  change: Change
}) {
  const [editing, setEditing] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [calendar, setCalendar] = useState(plan.design?.calendar)
  const [first, last] = plan.schedule.sessions
  const [schedule, setSchedule] = useState({
    first: first.date,
    last: last.date,
    minutes: String(first.minutes),
  })
  const [text, setText] = useState("")
  const event = useRef({ text: "", id: "" })
  const card = plan.card
  function answer(e: FormEvent) {
    e.preventDefault()
    if (!card || !text.trim() || pending) return
    if (event.current.text !== text) event.current = { text, id: crypto.randomUUID() }
    void change("answer", { task: card.task_id, event: event.current.id, text })
  }
  function revise(e: FormEvent) {
    e.preventDefault()
    void change("revise", {
      revision: plan.revision,
      ...(calendar
        ? { calendar }
        : { days: [schedule.first, schedule.last], minutes: Number(schedule.minutes) }),
    })
  }
  return (
    <section className="panel detail">
      <div className="panel-heading">
        <h3>
          {card ? card.stage + (plan.design ? "단계 점검" : "회차 과제") : stateNames[plan.status]}
        </h3>
        {card && (
          <span className="count">
            {plan.design ? "점검일 " : ""}
            {card.date} · {plan.design ? "단계 합계 " : ""}
            {card.minutes}분
          </span>
        )}
      </div>
      <div className="detail-body">
        {plan.status === "draft" && (
          <>
            {plan.capacity && (
              <p>
                진행 중인 목표 {plan.capacity.active} / {plan.capacity.limit}개
                {plan.capacity.active >= plan.capacity.limit && (
                  <>
                    {" "}
                    ·{" "}
                    <Link className="study-link" to="/study">
                      진행 중인 목표
                    </Link>
                    를 완료하거나 종료하면 이 초안을 시작할 수 있습니다.
                  </>
                )}
              </p>
            )}
            <p>
              계획을 채택하면 코치가 합의한 학습일에 답안을 기다리는 과제를 이 화면에서 한 번
              알려줍니다.
            </p>
            {editing ? (
              <form className="direction-form" onSubmit={revise}>
                {calendar ? (
                  <CalendarFields value={calendar} onChange={setCalendar} />
                ) : (
                  <ScheduleFields value={schedule} onChange={setSchedule} />
                )}
                <div className="study-buttons">
                  <Button type="submit" disabled={pending || calendar?.weekdays.length === 0}>
                    일정 저장
                  </Button>
                  <Button variant="outline" disabled={pending} onClick={() => setEditing(false)}>
                    수정 취소
                  </Button>
                </div>
              </form>
            ) : (
              <div className="study-buttons">
                <Button
                  className="primary-action"
                  disabled={
                    pending || (!!plan.capacity && plan.capacity.active >= plan.capacity.limit)
                  }
                  onClick={() => void change("accept", { revision: plan.revision })}
                >
                  {plan.diagnosis ? "기존 초안으로 시작하기" : "계획 채택하고 첫 과제 열기"}
                </Button>
                <Button variant="outline" disabled={pending} onClick={() => setEditing(true)}>
                  일정 수정
                </Button>
              </div>
            )}
          </>
        )}
        {card && (
          <form className="study-answer" onSubmit={answer}>
            <h3>{card.question}</h3>
            <OrderTable orders={card.orders} />
            <h4>이번 회차의 통과 기준</h4>
            <ul className="criteria">
              {card.rubric?.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
            <label htmlFor="answer-text">내 답안</label>
            <textarea
              id="answer-text"
              required
              maxLength={8000}
              rows={5}
              disabled={pending}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
            <Button type="submit" className="primary-action" disabled={pending || !text.trim()}>
              답안 제출
            </Button>
          </form>
        )}
        {plan.status === "completed" && (
          <p>
            {plan.schedule.sessions.length}단계를 마쳤습니다. 아래 기록에서 마지막 통과 판정과 답안
            근거를 확인할 수 있습니다.{" "}
            <Link className="study-link" to={"/whoami?goal=" + plan.session}>
              WhoAmI에서 달성 경험 확인하기
            </Link>
          </p>
        )}
        {plan.status === "rejected" && (
          <p>이 계획은 종료되었습니다. 제출한 답안은 아래 기록에서 다시 볼 수 있습니다.</p>
        )}
        {["draft", "active", "final"].includes(plan.status) && (
          <div className="end-plan">
            {stopping ? (
              <>
                <p>이 계획을 종료하면 추가 답안을 제출할 수 없습니다.</p>
                <div className="study-buttons">
                  <Button
                    variant="outline"
                    disabled={pending}
                    onClick={() => void change("reject", { revision: plan.revision })}
                  >
                    계획 종료 확정
                  </Button>
                  <Button variant="ghost" disabled={pending} onClick={() => setStopping(false)}>
                    계속 학습하기
                  </Button>
                </div>
              </>
            ) : (
              <Button variant="ghost" disabled={pending} onClick={() => setStopping(true)}>
                계획 종료
              </Button>
            )}
          </div>
        )}
      </div>
    </section>
  )
}

function PlanDetail({ session, onChange }: { session: string; onChange: () => void }) {
  const url = "/plans/" + encodeURIComponent(session)
  const { data: plan, setData, error, reload } = usePlanResource<StudyPlan>(url)
  const [pending, setPending] = useState(""),
    [issue, setIssue] = useState("")
  const busy = useRef(false)
  async function change(action: string, body: object) {
    if (busy.current) return false
    busy.current = true
    setPending(action)
    setIssue("")
    try {
      setData(await request<StudyPlan>(url + "/" + action, body))
      onChange()
      return true
    } catch (e) {
      setIssue(e instanceof Error ? e.message : "연결이 끊어졌습니다.")
      return false
    } finally {
      busy.current = false
      setPending("")
    }
  }
  if (error) return <Retry message={error} retry={reload} />
  if (!plan) return <p className="empty">학습 계획을 불러오는 중…</p>
  const node = evidenceNode(plan.source)
  const history = [...plan.history].reverse()
  return (
    <>
      <Link className="study-link back" to="/study">
        <ArrowLeft size={15} />
        전체 학습 계획
      </Link>
      <div className="hero">
        <div className="hero-copy">
          <div className="overline">
            <BookOpen size={15} />
            {stateNames[plan.status]} · {plan.revision}판
          </div>
          <h2>{plan.question}</h2>
          <p className="hero-note">{plan.goal}</p>
        </div>
        <div className="prism" aria-hidden="true" />
      </div>
      {plan.design && (
        <section className="panel detail">
          <div className="panel-heading">
            <h3>구체화한 학습 목표</h3>
            <span className="count">
              {plan.design.difficulty} · {plan.schedule.sessions.length}단계
            </span>
          </div>
          <div className="detail-body">
            <p>
              <strong>결과물</strong> · {plan.design.answers.outcome}
            </p>
            <p>
              <strong>성공 기준</strong> · {plan.design.answers.success}
            </p>
            {plan.design.answers.starting_point && (
              <p>
                <strong>출발점</strong> · {plan.design.answers.starting_point}
              </p>
            )}
            <p>
              <strong>설계 이유</strong> · {plan.design.rationale}
            </p>
            {plan.design.profile_items.length > 0 && (
              <details className="fold">
                <summary>설계에 사용한 WhoAmI {plan.design.profile_revision}판</summary>
                <ul>
                  {plan.design.profile_items.map((i) => (
                    <li key={i.id}>
                      {i.category} · {i.text} <PracticeNote item={i} />
                    </li>
                  ))}
                </ul>
              </details>
            )}
            <p>
              계획 기준일 {plan.design.calendar.start_date} · 학습일당 최소 확보 시간{" "}
              {plan.design.calendar.daily_minutes}분
            </p>
          </div>
        </section>
      )}
      <div className="columns study-columns">
        <section className="panel detail">
          <div className="panel-heading">
            <h3>내 학습 일정</h3>
            <span className="count">
              {plan.schedule.days}일 · 예정 {plan.schedule.planned_minutes}분
            </span>
          </div>
          <div className="detail-body">
            <p>{plan.schedule.basis}</p>
            <ol className="study-dates">
              {plan.schedule.sessions.map((s, i) => (
                <li key={s.date}>
                  <strong>
                    {s.title
                      ? i + 1 + "단계 · " + s.title + " · " + s.minutes + "분"
                      : i + 1 + "회차 · " + s.date + " · " + s.minutes + "분"}
                  </strong>
                  {s.study_days && (
                    <>
                      <p>{s.method}</p>
                      <p>점검일 {s.date}</p>
                      <details className="fold">
                        <summary>날짜별 학습 시간 · {s.study_days.length}일</summary>
                        <ul>
                          {s.study_days.map((d) => (
                            <li key={d.date}>
                              {d.date} · {d.minutes}분
                            </li>
                          ))}
                        </ul>
                      </details>
                    </>
                  )}
                  <p>{s.prompt}</p>
                  <details className="fold">
                    <summary>활동별 예정 시간</summary>
                    <ul>
                      {s.activities.map((a) => (
                        <li key={a.activity}>
                          {a.activity} · {a.minutes}분
                        </li>
                      ))}
                    </ul>
                  </details>
                  <details className="fold">
                    <summary>{i + 1}회차 통과 기준</summary>
                    <ul>
                      {s.rubric.map((r) => (
                        <li key={r}>{r}</li>
                      ))}
                    </ul>
                  </details>
                </li>
              ))}
            </ol>
            <h4>
              {plan.source.origin === "profile"
                ? "방향을 선택한 자기소개 항목"
                : plan.source.origin === "direct"
                  ? "직접 입력한 질문"
                  : "계획의 근거가 된 발언"}
            </h4>
            <blockquote>{plan.source.quote}</blockquote>
            {plan.source.profile_revision && (
              <Link className="study-link" to={"/whoami/" + plan.source.profile_revision}>
                방향을 선택할 때의 WhoAmI {plan.source.profile_revision}판 보기
              </Link>
            )}
            {!!plan.source.matched_terms?.length && (
              <p>선택한 목표와 연결된 표현 · {plan.source.matched_terms.join(", ")}</p>
            )}
            <a
              className="study-link"
              href={"/rdf.html#" + encodeURIComponent("urn:personal-kg:study:" + plan.session)}
            >
              RDF에서 이 계획과 근거 보기 <ArrowRight size={15} />
            </a>
            {node && (
              <Link className="study-link" to={"/graph/" + node}>
                그래프에서 원문 보기 <ArrowRight size={15} />
              </Link>
            )}
          </div>
        </section>
        <div className="study-work">
          {plan.status === "draft" && !plan.design && (
            <EntryDiagnostic key={plan.revision} plan={plan} pending={!!pending} change={change} />
          )}
          <FinalExam plan={plan} pending={!!pending} change={change} />
          {history[0] && (!plan.final || plan.final.phase === "planned") && (
            <div className="next" role="status">
              <h3>최근 판정 · {actionLabel(history[0].result)}</h3>
              <p>{history[0].result.reason}</p>
              <a
                className="study-link"
                href="#study-history"
                onClick={(e) => {
                  e.preventDefault()
                  document.getElementById("study-history")?.focus()
                }}
              >
                답안 근거 보기
              </a>
            </div>
          )}
          <StudyJournal plan={plan} busy={!!pending} change={change} />
          <StageTimes plan={plan} pending={!!pending} change={change} />
          <StudyActions
            key={[
              plan.status === "draft" ? plan.revision : null,
              plan.status,
              plan.card?.task_id,
            ].join("/")}
            plan={plan}
            pending={!!pending}
            change={change}
          />
          {pending && (
            <p role="status">
              {pending === "open-final"
                ? "코치가 새 사례를 준비하고 있습니다…"
                : pending === "answer" || pending === "diagnose" || pending === "final-answer"
                  ? "코치가 답안과 기준을 대조하고 있습니다…"
                  : "계획 변경을 저장하고 있습니다…"}
            </p>
          )}
          {issue && (
            <Retry
              message={issue}
              retry={() => {
                setIssue("")
                reload()
              }}
            />
          )}
          {plan.notice && <p role="status">{plan.notice}</p>}
        </div>
      </div>
      {plan.status !== "draft" && plan.diagnosis && (
        <EntryDiagnostic plan={plan} pending={!!pending} change={change} />
      )}
      {history.length > 0 && (
        <section id="study-history" tabIndex={-1} className="panel study-history">
          <div className="panel-heading">
            <h3>답안과 판정 근거</h3>
            <span className="count">{history.length}건</span>
          </div>
          {history.map((row, i) => (
            <details key={row.id} open={i === 0} className="fold">
              <summary>
                {row.attempt}번째 답안 · {row.exercise.stage}회차 · {actionLabel(row.result)}
              </summary>
              <Feedback row={row} />
            </details>
          ))}
        </section>
      )}
    </>
  )
}

export function Study({ onChange }: { onChange: () => void }) {
  const { session } = useParams()
  return session ? <PlanDetail key={session} session={session} onChange={onChange} /> : <PlanList />
}
