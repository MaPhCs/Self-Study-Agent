import { useState, type FormEvent } from "react"
import type { StudyPlan } from "./study"
import { Button } from "./ui/button"

type Entry = {
  id: string
  version: number
  day: string
  stage: number
  minutes: number
  activity: string
  outcome: string
}
export type DesignItem = {
  id: string
  category: string
  text: string
  practice?: {
    session: string
    count: number
    minutes: number
    outcome: { day: string; outcome: string } | null
  }
}
export function PracticeNote({ item }: { item: DesignItem }) {
  const practice = item.practice
  return practice ? (
    <small>
      학습 로그 {practice.count}건 · {practice.minutes}분
      {practice.outcome && (
        <>
          {" "}
          · {practice.outcome.day}에 기록한 결과물 또는 관찰 “{practice.outcome.outcome}”
        </>
      )}
    </small>
  ) : null
}
export type Journal = { entries: Entry[]; minutes: number; started: boolean; today: string }

export function StudyJournal({
  plan,
  busy,
  change,
}: {
  plan: StudyPlan
  busy: boolean
  change: (action: string, body: object) => Promise<boolean>
}) {
  const [editing, setEditing] = useState<Entry | null>(null)
  const [removing, setRemoving] = useState("")
  const [notice, setNotice] = useState("")
  const { entries, today, started, minutes } = plan.journal
  if (!started) return null
  function start(entry?: Entry) {
    setNotice("")
    setRemoving("")
    setEditing(
      entry || {
        id: crypto.randomUUID(),
        version: 0,
        day: today,
        stage: plan.card?.stage ?? plan.schedule.sessions.length,
        minutes: 0,
        activity: "",
        outcome: "",
      },
    )
  }
  async function save(event: FormEvent) {
    event.preventDefault()
    if (!editing) return
    const { id, ...values } = editing
    if (await change("save-log", { entry: id, ...values })) {
      setEditing(null)
      setNotice("학습 로그를 저장했습니다.")
    }
  }
  async function remove(row: Entry) {
    if (await change("delete-log", { entry: row.id, version: row.version })) {
      setRemoving("")
      setNotice("학습 로그를 삭제했습니다.")
    }
  }
  return (
    <section className="panel detail" aria-labelledby="journal-title">
      <div className="panel-heading">
        <h3 id="journal-title">학습 로그</h3>
        <span className="count">
          {entries.length}건 · 기록한 시간 {minutes}분
        </span>
      </div>
      <div className="detail-body">
        {!entries.length && <p>오늘 공부한 내용이나 만든 결과물을 첫 로그로 남겨 보세요.</p>}
        {!editing && (
          <Button disabled={busy} onClick={() => start()}>
            로그 쓰기
          </Button>
        )}
        {editing && (
          <form className="study-answer" onSubmit={save}>
            <div className="dates">
              <label>
                실제 학습일
                <input
                  type="date"
                  required
                  max={today}
                  value={editing.day}
                  onChange={(e) => setEditing({ ...editing, day: e.target.value })}
                />
              </label>
              <label>
                학습 단계
                <select
                  value={editing.stage}
                  onChange={(e) => setEditing({ ...editing, stage: Number(e.target.value) })}
                >
                  {plan.schedule.sessions.map((s, i) => (
                    <option key={i} value={i + 1}>
                      {i + 1}단계{s.title && " · " + s.title}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                공부한 시간(분)
                <input
                  type="number"
                  required
                  min={1}
                  max={1440}
                  value={editing.minutes || ""}
                  onChange={(e) => setEditing({ ...editing, minutes: Number(e.target.value) })}
                />
              </label>
            </div>
            <label>
              공부한 내용
              <textarea
                required
                rows={3}
                maxLength={2000}
                value={editing.activity}
                onChange={(e) => setEditing({ ...editing, activity: e.target.value })}
              />
            </label>
            <label>
              결과물 또는 새로 알게 된 점 (선택)
              <textarea
                rows={2}
                maxLength={2000}
                value={editing.outcome}
                onChange={(e) => setEditing({ ...editing, outcome: e.target.value })}
              />
            </label>
            <div className="study-buttons">
              <Button type="submit" disabled={busy || !editing.activity.trim()}>
                학습 로그 저장
              </Button>
              <Button
                type="button"
                variant="ghost"
                disabled={busy}
                onClick={() => setEditing(null)}
              >
                취소
              </Button>
            </div>
          </form>
        )}
        {notice && <p role="status">{notice}</p>}
        {entries.map((row) => (
          <article className="fold journal-row" key={row.id}>
            <h4>
              {row.day} · {row.stage}단계 · {row.minutes}분
            </h4>
            <p>{row.activity}</p>
            {row.outcome && <blockquote>{row.outcome}</blockquote>}
            {!editing && (
              <div className="study-buttons">
                {removing === row.id ? (
                  <>
                    <span>이 기록을 삭제할까요?</span>
                    <Button variant="outline" disabled={busy} onClick={() => void remove(row)}>
                      삭제 확정
                    </Button>
                    <Button variant="ghost" disabled={busy} onClick={() => setRemoving("")}>
                      취소
                    </Button>
                  </>
                ) : (
                  <>
                    <Button variant="outline" disabled={busy} onClick={() => start(row)}>
                      수정
                    </Button>
                    <Button variant="ghost" disabled={busy} onClick={() => setRemoving(row.id)}>
                      삭제
                    </Button>
                  </>
                )}
              </div>
            )}
          </article>
        ))}
      </div>
    </section>
  )
}
