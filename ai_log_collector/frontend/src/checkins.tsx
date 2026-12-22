import { useEffect, useState } from "react"
import { CalendarCheck } from "lucide-react"
import { Link, useLocation } from "react-router"
import { Button } from "./ui/button"

type Notice = {
  session: string
  task_id: string
  stage: number
  revision: number
  scheduled_date: string
  issued_on: string
  minutes: number
  topic: string
  prompt: string
  reason: string
}

export function Checkins({ version }: { version: number }) {
  const { pathname } = useLocation()
  const [notices, setNotices] = useState<Notice[]>([])
  const [loadIssue, setLoadIssue] = useState("")
  const [actionIssue, setActionIssue] = useState("")
  const [closing, setClosing] = useState("")
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let latest = 0
    async function load() {
      if (document.hidden) return
      const request = ++latest
      try {
        const response = await fetch("/check-ins", {
          headers: { "X-Coach-View": "personal" },
          signal: controller.signal,
        })
        if (!response.ok) throw new Error()
        const inbox = (await response.json()) as { notices: Notice[]; unavailable: number }
        if (!controller.signal.aborted && request === latest) {
          setNotices(inbox.notices)
          setLoadIssue(inbox.unavailable ? "일부 계획의 점검 일정을 읽지 못했습니다." : "")
        }
      } catch {
        if (!controller.signal.aborted && request === latest)
          setLoadIssue("학습 일정 점검을 불러오지 못했습니다.")
      }
    }
    void load()
    const timer = window.setInterval(load, 15000)
    document.addEventListener("visibilitychange", load)
    return () => {
      controller.abort()
      window.clearInterval(timer)
      document.removeEventListener("visibilitychange", load)
    }
  }, [pathname, refresh, version])

  async function dismiss(n: Notice) {
    setClosing(n.session)
    setActionIssue("")
    try {
      const response = await fetch(
        "/plans/" + encodeURIComponent(n.session) + "/dismiss-check-in",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ task: n.task_id }),
        },
      )
      if (!response.ok) {
        const failure = await response.json()
        throw new Error(failure.error)
      }
      setNotices((rows) =>
        rows.filter((row) => row.session !== n.session || row.task_id !== n.task_id),
      )
    } catch (e) {
      setActionIssue(e instanceof Error ? e.message : "점검을 닫지 못했습니다.")
    } finally {
      setClosing("")
      setRefresh((v) => v + 1)
    }
  }
  if (!notices.length && !loadIssue && !actionIssue) return null
  return (
    <section className="panel checkin-panel" aria-label="학습 일정 점검">
      <div className="panel-heading">
        <h2>
          <CalendarCheck size={18} />
          학습 일정 점검
        </h2>
      </div>
      {notices.map((n) => (
        <article className="detail-body" key={n.session + "/" + n.task_id}>
          <div className="row-meta">
            합의한 학습일 {n.scheduled_date} · {n.stage}회차 · 예정 {n.minutes}분
          </div>
          <h3>{n.topic}</h3>
          <p>{n.prompt}</p>
          <details className="fold">
            <summary>점검한 이유</summary>
            <p>{n.reason}</p>
            <p>
              계획 {n.revision}판 · 점검일 {n.issued_on} (한국 날짜)
            </p>
            <a
              className="study-link"
              href={
                "/rdf.html#" +
                encodeURIComponent("urn:personal-kg:study:" + n.session + "/check-in/" + n.task_id)
              }
            >
              그래프에서 점검 근거 보기
            </a>
          </details>
          <div className="study-buttons">
            {pathname !== "/study/" + n.session && (
              <Link className="study-link" to={"/study/" + n.session}>
                과제 열기
              </Link>
            )}
            <Button variant="outline" disabled={!!closing} onClick={() => void dismiss(n)}>
              이번 점검 닫기
            </Button>
          </div>
        </article>
      ))}
      {(loadIssue || actionIssue) && (
        <div role="alert" className="study-error">
          {actionIssue || loadIssue}{" "}
          <Button
            variant="outline"
            onClick={() => {
              setActionIssue("")
              setRefresh((v) => v + 1)
            }}
          >
            다시 확인
          </Button>
        </div>
      )}
    </section>
  )
}
