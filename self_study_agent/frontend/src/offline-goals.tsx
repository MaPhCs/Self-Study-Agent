import { Link } from "react-router"
import { savedBriefs } from "./offline"

export function OfflineGoals() {
  const briefs = savedBriefs()
  return <section className="panel detail">
    <div className="panel-heading"><h2>저장한 학습 설계 조건</h2></div>
    <div className="detail-body">
      <p>이 파일에서 정한 목표와 조건입니다. 맞춤 단계 생성과 답안 평가는 모델을 연결한 로컬 코치에서 진행합니다.</p>
      {!briefs.length && <p>아직 저장한 목표가 없습니다.</p>}
      {briefs.map(b => <article className="question-option" key={b.id}>
        <h3>{b.question || b.goal}</h3>
        <p>{b.question ? "직접 입력" : "추천 목표"} · WhoAmI {b.profile_revision}판 · {b.design.difficulty}</p>
        <p>결과물 · {b.design.outcome}</p><p>성공 기준 · {b.design.success}</p>
        <p>{b.design.start_date}부터 · {b.design.weekdays.map(d => "월화수목금토일"[d]).join("·")} · 하루 {b.design.daily_minutes}분</p>
      </article>)}
      <div className="study-buttons"><Link className="study-link" to="/directions">추천 학습 목표</Link>
        <Link className="study-link" to="/question">내 질문으로 시작</Link></div>
    </div>
  </section>
}
