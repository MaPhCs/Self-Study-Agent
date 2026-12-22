import { useRef, useState } from "react"
import { Link, useNavigate } from "react-router"
import { checkNames } from "./data"
import { OrderTable } from "./results"
import type { StudyPlan } from "./study"
import { Button } from "./ui/button"

type Check = { criterion: string; status: string; quote: string }
type Attempt = {
  event: string
  at: string
  answer: string
  checks: Check[]
  result: string
  reason: string
  model: string
}
type Practice = { stage: number; criteria: string[]; attempts: Attempt[] }
type Round = {
  number: number
  material: string
  prompt: string
  attempts: Attempt[]
  practice: Practice[]
  decisions: { choice: string; event: string }[]
}
export type FinalExamState = {
  version: number
  phase: string
  criteria: { criterion: string; stage: number }[]
  rounds: Round[]
  choice?: string
}
const choices: Record<string, string> = {
  practice: "해당 단계 재학습",
  direction: "다른 학습 방향",
  finish: "검토 마침",
  stop: "계획 종료",
}
const outcomes: Record<string, string> = {
  passed: "통과",
  review: "보완 필요",
  clarify: "추가 근거 필요",
}

function Attempts({ rows, session }: { rows: Attempt[]; session: string }) {
  return (
    <>
      {rows.map((row, index) => (
        <details className="fold" key={row.event} open={index === rows.length - 1}>
          <summary>
            {index + 1}번째 답안 · {outcomes[row.result]}
          </summary>
          <blockquote>{row.answer}</blockquote>
          <p>{row.reason}</p>
          <ul className="criteria">
            {row.checks.map((c) => (
              <li key={c.criterion}>
                <strong>{checkNames[c.status]}</strong> · {c.criterion}
                {c.quote && <blockquote>{c.quote}</blockquote>}
              </li>
            ))}
          </ul>
          <a
            className="study-link"
            href={
              "/rdf.html#" +
              encodeURIComponent("urn:personal-kg:study:" + session + "/final-review/" + row.event)
            }
          >
            그래프에서 답안과 판정 근거 보기
          </a>
        </details>
      ))}
    </>
  )
}

export function FinalExam({
  plan,
  pending,
  change,
}: {
  plan: StudyPlan
  pending: boolean
  change: (action: string, body: object) => Promise<boolean>
}) {
  const f = plan.final
  const navigate = useNavigate()
  const [text, setText] = useState("")
  const request = useRef({ key: "", event: "" })
  if (!f) return null
  const { phase, criteria, rounds } = f
  const current = rounds.at(-1)
  const practice = current?.practice.at(-1)
  const exercise = practice && plan.schedule.sessions[practice.stage - 1]
  const sending = ["testing", "clarify", "practice"].includes(phase)
  async function submit(action: string, fields: object = {}) {
    if (pending || !f) return
    const body = { version: f.version, ...fields }
    const key = JSON.stringify([action, body])
    if (request.current.key !== key) request.current = { key, event: crypto.randomUUID() }
    if (await change(action, { ...body, event: request.current.event })) {
      setText("")
      if (action === "final-choice" && "choice" in fields && fields.choice === "direction")
        navigate("/directions")
    }
  }
  if (phase === "planned")
    return (
      <details className="panel detail fold">
        <summary>최종 테스트 기준</summary>
        <div className="detail-body">
          <p>모든 단계 점검을 마치면 새로운 사례로 아래 기준을 확인합니다.</p>
          <ul>
            {criteria.map((c) => (
              <li key={c.criterion}>{c.criterion}</li>
            ))}
          </ul>
        </div>
      </details>
    )
  return (
    <section className="panel detail" aria-labelledby="final-heading">
      <div className="panel-heading">
        <h3 id="final-heading">최종 테스트</h3>
        {current && <span className="count">{current.number}차</span>}
      </div>
      <div className="detail-body">
        {phase === "ready" && (
          <>
            <p>
              {current
                ? "보완 연습을 통과했습니다. 다른 사례에 같은 기준을 적용해 보세요."
                : "모든 단계 점검을 통과했습니다. 새로운 사례에서 목표를 혼자 수행해 보세요."}
            </p>
            <Button disabled={pending} onClick={() => void submit("open-final")}>
              {current ? "새 사례로 재시험 시작" : "최종 테스트 시작"}
            </Button>
          </>
        )}
        {rounds.map((r) => (
          <details className="fold" key={r.number} open={r.number === current?.number}>
            <summary>{r.number}차 과제와 검토 기록</summary>
            <blockquote>{r.material}</blockquote>
            <p>{r.prompt}</p>
            <details className="fold" open={!r.attempts.length}>
              <summary>채점 기준</summary>
              <ul>
                {criteria.map((c) => (
                  <li key={c.criterion}>{c.criterion}</li>
                ))}
              </ul>
            </details>
            <Attempts rows={r.attempts} session={plan.session} />
            {r.practice.map((p) => (
              <div className="fold" key={p.stage}>
                <h4>{p.stage}단계 보완 연습</h4>
                <p>{plan.schedule.sessions[p.stage - 1].prompt}</p>
                <OrderTable orders={plan.schedule.sessions[p.stage - 1].orders} />
                <ul>
                  {p.criteria.map((c) => (
                    <li key={c}>{c}</li>
                  ))}
                </ul>
                <Attempts rows={p.attempts} session={plan.session} />
              </div>
            ))}
            {r.decisions.length > 0 && (
              <p>내가 선택한 다음 단계 · {r.decisions.map((d) => choices[d.choice]).join(" → ")}</p>
            )}
          </details>
        ))}
        {phase === "practice" && exercise && (
          <p>
            현재 {practice!.stage}단계입니다. 보완 기준을 충족하는 답을 제출하면 다음 연습이나
            재시험이 열립니다.
          </p>
        )}
        {phase === "clarify" && (
          <p>근거가 부족한 기준을 보충해 주세요. 같은 테스트에 제출한 답안을 함께 점검합니다.</p>
        )}
        {sending && (
          <form
            className="study-answer"
            onSubmit={(e) => {
              e.preventDefault()
              void submit("final-answer", { text })
            }}
          >
            <label>
              {phase === "practice"
                ? "보완 연습 답안"
                : phase === "clarify"
                  ? "보충 답안"
                  : "최종 답안"}
              <textarea
                required
                rows={4}
                maxLength={8000}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
            </label>
            <Button type="submit" disabled={pending || !text.trim()}>
              답안 검토받기
            </Button>
          </form>
        )}
        {["clarify", "review"].includes(phase) && (
          <p>
            미충족 기준이 있는{" "}
            {Array.from(
              new Set(
                criteria
                  .filter((c) =>
                    current?.attempts
                      .at(-1)
                      ?.checks.some((k) => k.criterion === c.criterion && k.status !== "met"),
                  )
                  .map((c) => c.stage),
              ),
            ).join("·")}
            단계에서 보완할 수 있습니다.
          </p>
        )}
        {phase === "passed" && (
          <p>모든 기준을 충족했습니다. 검토를 마치면 WhoAmI에서 달성 경험을 확인할 수 있습니다.</p>
        )}
        <div className="study-buttons">
          {["clarify", "review"].includes(phase) && (
            <Button
              disabled={pending}
              onClick={() => void submit("final-choice", { choice: "practice" })}
            >
              부족한 기준 재학습
            </Button>
          )}
          {phase === "passed" && (
            <Button
              disabled={pending}
              onClick={() => void submit("final-choice", { choice: "finish" })}
            >
              검토 마치기
            </Button>
          )}
          {["passed", "clarify", "review", "practice"].includes(phase) && (
            <Button
              variant="outline"
              disabled={pending}
              onClick={() => void submit("final-choice", { choice: "direction" })}
            >
              다른 학습 방향 선택
            </Button>
          )}
          {phase === "closed" && f.choice === "direction" && (
            <Link className="study-link" to="/directions">
              학습 방향 보기
            </Link>
          )}
        </div>
      </div>
    </section>
  )
}
