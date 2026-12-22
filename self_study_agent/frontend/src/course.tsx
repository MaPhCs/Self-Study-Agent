import { useRef, useState, type FormEvent } from "react"
import { Link } from "react-router"
import { PracticeNote, type DesignItem } from "./journal"
import { CalendarFields, type StudyCalendar } from "./calendar"
import { localPlans, request, Retry, usePlanResource, type StudyPlan } from "./study"
import { offlineSeed, saveBrief } from "./offline"
import { Button } from "./ui/button"

type Source = {
  unit: string
  source?: string
  edition?: string
  question?: string
  profile_item?: string
  profile_revision?: number
}
type Context = {
  today: string
  profile_revision: number
  items: DesignItem[]
}

export function GoalPlanner({
  source,
  goal,
  onSaving,
}: {
  source: Source
  goal: string
  onSaving?: (busy: boolean) => void
}) {
  const [open, setOpen] = useState(source.question !== undefined)
  if (!localPlans && !offlineSeed) return <p>목표와 일정을 설계하려면 로컬 코치에서 열어 주세요.</p>
  if (!open) return <Button onClick={() => setOpen(true)}>이 목표 구체화하기</Button>
  return <GoalInputs source={source} goal={goal} onSaving={onSaving} />
}

function GoalInputs({
  source,
  goal,
  onSaving,
}: {
  source: Source
  goal: string
  onSaving?: (busy: boolean) => void
}) {
  const { data: context, error, reload } = usePlanResource<Context>("/planning-context")
  if (error) return <Retry message={error} retry={reload} />
  if (!context) return <p>WhoAmI와 기준일을 불러오는 중…</p>
  if (source.profile_revision !== undefined && context.profile_revision !== source.profile_revision)
    return (
      <p role="alert">
        WhoAmI가 바뀌었습니다.{" "}
        <Link className="study-link" to="/whoami">
          현재 판 확인하기
        </Link>
      </p>
    )
  return <CourseForm context={context} source={source} goal={goal} onSaving={onSaving} />
}

function CourseForm({
  context,
  source,
  goal,
  onSaving,
}: {
  context: Context
  source: Source
  goal: string
  onSaving?: (busy: boolean) => void
}) {
  const [stage, setStage] = useState<"goal" | "calendar">("goal")
  const [outcome, setOutcome] = useState(""),
    [success, setSuccess] = useState(""),
    [starting, setStarting] = useState("")
  const [difficulty, setDifficulty] = useState("기초")
  const [calendar, setCalendar] = useState<StudyCalendar>({
    start_date: context.today,
    daily_minutes: 0,
    weekdays: [],
  })
  const [items, setItems] = useState(
    context.items
      .filter(
        (i) => i.id === source.profile_item || ["선호 방법", "시간 제약"].includes(i.category),
      )
      .map((i) => i.id),
  )
  const [brief, setBrief] = useState(false)
  const [draft, setDraft] = useState<StudyPlan>(),
    [pending, setPending] = useState(false),
    [issue, setIssue] = useState("")
  const submission = useRef({ key: "", session: "" }),
    busy = useRef(false)
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (stage === "goal") {
      setStage("calendar")
      return
    }
    if (busy.current) return
    const design = {
      outcome: outcome.trim(),
      success: success.trim(),
      starting_point: starting.trim(),
      difficulty,
      profile_items: items,
      ...calendar,
    }
    const body = { ...source, profile_revision: context.profile_revision, design },
      key = JSON.stringify(body)
    if (submission.current.key !== key)
      submission.current = { key, session: "study-" + crypto.randomUUID() }
    busy.current = true
    setPending(true)
    onSaving?.(true)
    setIssue("")
    try {
      if (offlineSeed) {
        saveBrief({ ...body, goal, id: submission.current.session })
        setBrief(true)
        return
      }
      setDraft(await request<StudyPlan>("/plans", { ...body, session: submission.current.session }))
    } catch (e) {
      setIssue(e instanceof Error ? e.message : "다시 시도해 주세요.")
    } finally {
      busy.current = false
      setPending(false)
      onSaving?.(false)
    }
  }
  if (brief) return <section className="next" role="status">
    <h3>학습 설계 조건을 저장했습니다</h3>
    <p>{goal} · {difficulty} · 학습일마다 {calendar.daily_minutes}분</p>
    <Link className="study-link" to="/study">저장한 목표와 조건 보기 →</Link>
  </section>
  if (draft)
    return (
      <section className="next" role="status">
        <h3>학습 계획 초안</h3>
        <p>{draft.goal}</p>
        <p>{draft.schedule.basis}</p>
        <ol>
          {draft.schedule.sessions.map((s) => (
            <li key={s.date}>
              {s.title} · {s.minutes}분 · {s.date} 점검
            </li>
          ))}
        </ol>
        <Link className="study-link" to={"/study/" + draft.session}>
          계획 검토하고 시작하기 →
        </Link>
      </section>
    )
  return (
    <form className="study-answer course-form" onSubmit={submit}>
      <fieldset disabled={pending}>
        {stage === "goal" ? (
          <>
            <h3>학습 목표 구체화</h3>
            <p>{goal}</p>
            <label>
              끝나면 무엇을 혼자 해내거나 만들고 싶나요?
              <textarea
                required
                maxLength={500}
                rows={2}
                placeholder="사용할 상황과 제출할 결과물을 적어 주세요."
                value={outcome}
                onChange={(e) => setOutcome(e.target.value)}
              />
            </label>
            <label>
              성공 여부를 어떻게 확인할까요?
              <textarea
                required
                maxLength={500}
                rows={2}
                placeholder="결과물에서 직접 확인할 수 있는 기준을 적어 주세요."
                value={success}
                onChange={(e) => setSuccess(e.target.value)}
              />
            </label>
            <label>
              지금 혼자 할 수 있는 일은 무엇인가요? (선택)
              <input
                maxLength={500}
                value={starting}
                onChange={(e) => setStarting(e.target.value)}
              />
            </label>
            <Button type="submit" disabled={!outcome.trim() || !success.trim()}>
              목표 확인하고 일정 설정
            </Button>
          </>
        ) : (
          <>
            <h3>학습 조건</h3>
            <p>
              <strong>결과물</strong> · {outcome}
              <br />
              <strong>성공 기준</strong> · {success}
            </p>
            <Button type="button" variant="outline" onClick={() => setStage("goal")}>
              목표 수정
            </Button>
            <fieldset>
              <legend>
                설계에 사용할 WhoAmI{" "}
                {context.profile_revision > 0 && context.profile_revision + "판"}
              </legend>
              {context.items.length ? (
                context.items.map((item) => (
                  <label className="profile-input" key={item.id}>
                    <input
                      type="checkbox"
                      checked={items.includes(item.id)}
                      disabled={item.id === source.profile_item}
                      onChange={(e) =>
                        setItems(
                          e.target.checked
                            ? [...items, item.id]
                            : items.filter((id) => id !== item.id),
                        )
                      }
                    />
                    <span>
                      {item.category} · {item.text} <PracticeNote item={item} />
                    </span>
                  </label>
                ))
              ) : (
                <p>확인한 항목이 없어 이번에 입력한 목표와 조건으로 설계합니다.</p>
              )}
            </fieldset>
            <label>
              목표 난이도
              <select value={difficulty} onChange={(e) => setDifficulty(e.target.value)}>
                <option value="기초">기초 · 개념과 독립 연습</option>
                <option value="응용">응용 · 새 사례에 적용</option>
                <option value="심화">심화 · 비교·분석과 독립 수행</option>
              </select>
            </label>
            <CalendarFields value={calendar} onChange={setCalendar} />
            <small>
              오늘은 {context.today} (한국)입니다. 선택한 요일에 확보 가능한 시간만 배정합니다.
            </small>
            <Button type="submit" disabled={pending || !calendar.weekdays.length}>
              {offlineSeed ? "학습 설계 조건 저장" : pending ? "코치가 계획을 설계하고 있습니다…" : "학습 계획 설계"}
            </Button>
            {issue && <p role="alert">{issue}</p>}
          </>
        )}
      </fieldset>
    </form>
  )
}
