import { useEffect, useRef, useState, type FormEvent } from "react"
import { Link } from "react-router"
import { request } from "./study"
import { Button } from "./ui/button"

type Feedback = {
  id: string; day: string; kind: "daily" | "request"; question: string; status: string
  context: { session: string; goal: string; stage: number | null; date: string | null; minutes: number | null;
    question: string; last_log: { day: string; minutes: number; outcome: string } | null }[]
  reply: { message: string; sources: string[]; model: string } | null
}
type History = { cadence: string; rows: Feedback[] }

export function ApiFeedback() {
  const [history, setHistory] = useState<History>()
  const [question, setQuestion] = useState("")
  const [busy, setBusy] = useState(false)
  const [issue, setIssue] = useState("")
  const [refresh, setRefresh] = useState(0)
  const submission = useRef({ id: "", text: "" })
  const sending = useRef(false)
  useEffect(() => {
    let active = true
    let sequence = 0
    const read = async () => {
      const version = ++sequence
      try {
        const result = await request<History>("/api-feedback")
        if (active && version === sequence) setHistory(result)
      } catch {
        if (active && version === sequence) setIssue("저장된 API 코칭을 읽지 못했습니다.")
      }
    }
    void read()
    const timer = window.setInterval(() => { if (!document.hidden) void read() }, 30000)
    return () => { active = false; window.clearInterval(timer) }
  }, [refresh])

  async function ask(event: FormEvent) {
    event.preventDefault()
    const text = question.trim()
    if (!text || sending.current) return
    if (submission.current.text !== text) submission.current = { text, id: crypto.randomUUID() }
    sending.current = true
    setBusy(true)
    setIssue("")
    try {
      await request<Feedback>("/api-feedback", { event: submission.current.id, question: text })
      submission.current = { text: "", id: "" }
      setQuestion("")
      setRefresh(v => v + 1)
    } catch (error) { setIssue(error instanceof Error ? error.message : "요청을 확인하지 못했습니다.") }
    finally { sending.current = false; setBusy(false) }
  }

  return <div className="api-coaching">
    <section className="panel detail">
      <div className="panel-heading"><h2>학습 코치에게 질문하기</h2></div>
      <div className="detail-body">
        {history && <p>{history.cadence === "daily_and_on_request"
          ? "합의한 학습일에는 진행 중인 목표를 모아 하루 한 번 코칭을 준비합니다. 추가 질문도 보낼 수 있습니다."
          : "궁금한 점을 보낼 때마다 진행 중인 목표와 최근 학습 기록을 근거로 답합니다."}</p>}
        <form className="study-answer" onSubmit={ask}>
          <label htmlFor="api-question">진행 중인 학습에 관한 질문</label>
          <textarea id="api-question" value={question} maxLength={500} rows={2} required disabled={busy}
            onChange={e => setQuestion(e.target.value)}/>
          <Button type="submit" disabled={busy || !question.trim()}>{busy ? "답변 받는 중…" : "API 코칭 요청"}</Button>
        </form>
        {issue && <p role="alert">{issue}</p>}
      </div>
    </section>
    <section className="panel detail">
      <div className="panel-heading"><h2>코칭 기록</h2></div>
      <div className="detail-body">
        {history && !history.rows.length && <p>아직 받은 코칭이 없습니다.</p>}
        {history?.rows.map(row => <article className="question-option" key={row.id}>
          <div className="row-meta">{row.day} · {row.kind === "daily" ? "학습일 자동 점검" : "직접 요청"}</div>
          <h3>{row.question || "오늘의 학습 안내"}</h3>
          {row.status === "done" && row.reply ? <>
            <p className="api-message">{row.reply.message}</p>
            {row.context.filter(c => row.reply!.sources.includes(c.session)).map(c =>
              <details className="fold" key={c.session}>
                <summary>답변에 사용한 근거 · {c.goal}</summary>
                {c.stage && <p>{c.stage}회차 · {c.date} · {c.minutes}분</p>}
                {c.question && <p>{c.question}</p>}
                {c.last_log && <p>최근 학습 로그 · {c.last_log.day} · {c.last_log.minutes}분 · {c.last_log.outcome}</p>}
                <Link className="study-link" to={"/study/" + c.session}>학습 계획 열기</Link>
              </details>)}
            <small>{row.reply.model}</small>
          </> : <p>{row.status === "pending" ? "코칭을 준비하고 있습니다." : "응답이 완료되지 않았습니다. 새 질문으로 다시 요청할 수 있습니다."}</p>}
        </article>)}
      </div>
    </section>
  </div>
}
