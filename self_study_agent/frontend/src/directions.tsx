import { ArrowRight, BookOpen, ChevronRight } from "lucide-react"
import { Link, useParams } from "react-router"
import { evidenceNode, type Direction } from "./data"
import { GoalPlanner } from "./course"
import { localPlans } from "./study"

export function Directions({ items }: { items: Direction[] }) {
  const { unit } = useParams()
  const selected = items.find((c) => c.unit === unit) ?? items[0]
  const node = selected && evidenceNode(selected.source)
  return (
    <>
      <div className="hero">
        <div className="hero-copy">
          <div className="overline">
            <BookOpen size={15} />
            개인 대화 기록
          </div>
          <h2>어떤 질문부터 공부할까요?</h2>
          <p className="hero-note">이전에 직접 남긴 발언에서 찾은 학습 방향입니다.</p>
          {localPlans && (
            <Link className="study-link" to="/question">
              내 질문으로 시작하기 <ArrowRight size={15} />
            </Link>
          )}
        </div>
        <div className="prism" aria-hidden="true" />
      </div>
      {!selected ? (
        <p className="panel empty">
          현재 지원 단원에서 추천 근거가 되는 사용자 발언을 찾지 못했습니다.
        </p>
      ) : (
        <div className="columns">
          <section className="panel list-panel">
            <div className="panel-heading">
              <h3>추천 학습 질문</h3>
              <span className="count">{items.length}개</span>
            </div>
            <ul className="answer-list">
              {items.map((c) => (
                <li key={c.unit}>
                  <Link
                    className="answer-row"
                    aria-current={selected.unit === c.unit ? "true" : undefined}
                    to={"/directions/" + c.unit}
                  >
                    <div className="row-meta">
                      <span>{c.title}</span>
                      <span>{c.source.timestamp.slice(0, 10)}</span>
                    </div>
                    <div className="row-answer">
                      <strong>{c.question}</strong>
                      <ChevronRight size={16} />
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
          <section className="panel detail">
            <div className="panel-heading">
              <h3>{selected.title}</h3>
            </div>
            <div className="detail-body">
              <h3>{selected.question}</h3>
              <h4>추천 근거 · 사용자 발언 · {selected.source.timestamp.slice(0, 10)}</h4>
              <p>{selected.reason}</p>
              <blockquote>{selected.source.quote}</blockquote>
              {node && (
                <div className="source-foot">
                  <Link to={"/graph/" + node}>
                    그래프에서 원문 연결 보기 <ArrowRight size={15} />
                  </Link>
                </div>
              )}
              <h4>이 방향의 학습 목표</h4>
              <p>{selected.goal}</p>
              {selected.preparation && (
                <p>
                  <strong>준비할 것</strong> · {selected.preparation}
                </p>
              )}
              <div className="next">
                <div className="overline">첫 확인 질문</div>
                <p>{selected.first_task}</p>
              </div>
              <details className="fold">
                <summary>회차 통과 기준</summary>
                <ul>
                  {selected.rubric.map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                </ul>
              </details>
              <GoalPlanner
                goal={selected.goal}
                key={selected.unit}
                source={{
                  unit: selected.unit,
                  source: selected.source.chunk_id,
                  edition: selected.source.edition,
                }}
              />
            </div>
          </section>
        </div>
      )}
    </>
  )
}
