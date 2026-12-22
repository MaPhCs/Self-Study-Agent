import { useState, type FormEvent } from "react"
import { MessageSquare } from "lucide-react"
import { Link } from "react-router"
import { evidenceNode, type Direction } from "./data"
import { GoalPlanner } from "./course"
import { OrderTable } from "./results"
import { request } from "./study"
import { Button } from "./ui/button"

export type Option = {
  unit: string
  title: string
  matched: string[]
  question: string
  goal: string
  preparation?: string
  first_task: string
  orders?: Record<string, number[]>
  rubric: string[]
}
type Preview = {
  profile_revision?: number
  question: string
  options: Option[]
  exploration?: Option
}

function RelatedEvidence({ direction }: { direction?: Direction }) {
  if (!direction) return null
  const node = evidenceNode(direction.source)
  if (!node) return null
  return (
    <details className="fold">
      <summary>같은 단원의 과거 대화 보기</summary>
      <p>추천 근거가 된 내 발언 · {direction.source.timestamp.slice(0, 10)}</p>
      <blockquote>{direction.source.quote}</blockquote>
      <Link className="study-link" to={"/graph/" + node} target="_blank" rel="noopener noreferrer">
        그래프에서 원문 열기 (새 탭)
      </Link>
    </details>
  )
}

export function DirectQuestion({ directions }: { directions: Direction[] }) {
  const [question, setQuestion] = useState("")
  const [preview, setPreview] = useState<Preview>()
  const [selected, setSelected] = useState<Option>()
  const [pending, setPending] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const options = selected
    ? [selected]
    : preview?.exploration
      ? [preview.exploration]
      : preview?.options

  async function inspect(event: FormEvent) {
    event.preventDefault()
    if (!question.trim() || pending) return
    setError("")
    setPending(true)
    try {
      setPreview(await request<Preview>("/question-options", { question }))
    } catch (e) {
      setError(e instanceof Error ? e.message : "연결을 다시 확인해 주세요.")
    } finally {
      setPending(false)
    }
  }

  return (
    <>
      <div className="hero">
        <div className="hero-copy">
          <div className="overline">
            <MessageSquare size={15} />내 학습 질문
          </div>
          <h2>무엇을 연습하고 싶나요?</h2>
          <p className="hero-note">궁금한 점을 적고, 학습 후에 해낼 일과 확인 방법을 정하세요.</p>
        </div>
        <div className="prism" aria-hidden="true" />
      </div>
      <section className="panel detail">
        <div className="panel-heading">
          <h3>내가 쓴 질문</h3>
        </div>
        <div className="detail-body">
          {selected && preview ? (
            <>
              <blockquote>{preview.question}</blockquote>
              <Button disabled={saving} onClick={() => setSelected(undefined)}>
                질문·목표 다시 고르기
              </Button>
            </>
          ) : (
            <form className="study-answer" onSubmit={inspect}>
              <label htmlFor="learning-question">공부하면서 궁금했던 점</label>
              <textarea
                id="learning-question"
                rows={3}
                maxLength={500}
                required
                value={question}
                disabled={pending}
                placeholder="예: 주문 수가 다른 두 매장은 판매량을 어떻게 비교할까?"
                onChange={(event) => {
                  setQuestion(event.target.value)
                  setPreview(undefined)
                  setError("")
                }}
              />
              <Button
                className="primary-action"
                type="submit"
                disabled={pending || !question.trim()}
              >
                {pending ? "확인 중…" : "연결되는 학습 목표 보기"}
              </Button>
              {error && <p role="alert">{error}</p>}
            </form>
          )}
        </div>
      </section>
      {preview && (
        <section className="panel detail question-options" aria-label="학습 목표">
          <div className="panel-heading">
            <h3>{selected ? "내가 선택한 목표" : "이번에 연습할 목표"}</h3>
          </div>
          <div className="detail-body">
            {!selected && (
              <p role="status">
                {preview.options.length
                  ? `질문의 표현과 연결된 목표가 ${preview.options.length}개 있습니다. 실제로 연습할 내용이 맞는지 확인해 주세요.`
                  : "입력한 주제로 원하는 결과물과 성공 기준을 정하면 코치가 맞춤 과정을 설계합니다."}
              </p>
            )}
            {options?.map((option) => (
              <article key={option.unit} className="question-option">
                <h4>
                  {option.unit === "question-exploration"
                    ? preview.question
                    : option.title + " · " + option.question}
                </h4>
                {option.matched.length > 0 && (
                  <p>
                    질문에서 찾은 표현 · {option.matched.map((term) => "‘" + term + "’").join(", ")}
                  </p>
                )}
                {option.preparation && (
                  <p>
                    <strong>준비할 것</strong> · {option.preparation}
                  </p>
                )}
                {option.unit !== "question-exploration" && (
                  <>
                    <p>{option.goal}</p>
                    <details className="fold">
                      <summary>첫 과제와 통과 기준 확인</summary>
                      <p>{option.first_task}</p>
                      <OrderTable orders={option.orders} />
                      <ul>
                        {option.rubric.map((r) => (
                          <li key={r}>{r}</li>
                        ))}
                      </ul>
                    </details>
                  </>
                )}
                {!preview.profile_revision && (
                  <RelatedEvidence direction={directions.find((d) => d.unit === option.unit)} />
                )}
                {selected ? (
                  <GoalPlanner
                    goal={
                      selected.unit === "question-exploration" ? preview.question : selected.goal
                    }
                    source={{
                      question: preview.question,
                      unit: selected.unit,
                      profile_revision: preview.profile_revision,
                    }}
                    onSaving={setSaving}
                  />
                ) : (
                  <Button onClick={() => setSelected(option)}>이 목표 구체화하기</Button>
                )}
              </article>
            ))}
          </div>
        </section>
      )}
    </>
  )
}
