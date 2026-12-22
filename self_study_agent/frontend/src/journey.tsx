import { useEffect } from "react"
import { Link, useNavigate, useParams } from "react-router"
import { ArrowLeft, ArrowRight, Network } from "lucide-react"

type RecordLine = { label: string; text: string; uri?: string }
type Frame = {
  number: number
  title: string
  section: string
  stem: string
  records: RecordLine[]
  chains?: RecordLine[][]
}
export type JourneyReport = {
  hasSnapshots?: boolean
  model: string
  edition: string
  archive_sha256: string
  frames: Frame[]
}

const graphLink = (uri: string) => "rdf.html#" + encodeURIComponent(uri)

export function Journey({ report }: { report: JourneyReport }) {
  const { step } = useParams()
  const navigate = useNavigate()
  const frame = report.frames.find((f) => String(f.number) === step) ?? report.frames[0]
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [frame.number])
  const path = (n: number) => "/journey/" + n
  return (
    <div className="journey" data-frame={frame.number}>
      <div className="journey-nav">
        <label>
          시연 단계{" "}
          <select value={frame.number} onChange={(e) => navigate(path(Number(e.target.value)))}>
            {report.frames.map((f) => (
              <option key={f.number} value={f.number}>
                {f.number}. {f.title}
              </option>
            ))}
          </select>
        </label>
        <small>
          합성 대화와 학습 답안 · 저장 기록 재생{" "}
          {report.hasSnapshots && (
            <>
              {" "}
              ·{" "}
              <a className="study-link" href="snapshots/index.html">
                스냅샷 모아보기
              </a>
            </>
          )}
        </small>
      </div>
      <header className="hero">
        <div className="hero-copy">
          <div className="overline">
            {frame.section} · {frame.number} / {report.frames.length}
          </div>
          <h2>{frame.title}</h2>
        </div>
      </header>
      {frame.chains?.map((chain, i) => (
        <section key={i} className="panel detail journey-chain">
          <h3>{chain.at(-1)?.text}</h3>
          <ol>
            {chain.map((n, j) => (
              <li key={n.uri}>
                <a href={graphLink(n.uri!)}>
                  <strong>{n.label}</strong>
                  <span>{n.text}</span>
                </a>
                {j < chain.length - 1 && <ArrowRight size={16} aria-label="연결" />}
              </li>
            ))}
          </ol>
        </section>
      ))}
      <section className="panel detail journey-records">
        {frame.records.map((r, i) => (
          <article key={i}>
            <h3>{r.label}</h3>
            <p>{r.text}</p>
            {r.uri && (
              <a className="study-link" href={graphLink(r.uri)}>
                <Network size={14} /> 그래프 근거 열기
              </a>
            )}
          </article>
        ))}
      </section>
      <nav aria-label="시연 단계 이동" className="study-buttons journey-controls">
        {frame.number > 1 && (
          <Link to={path(frame.number - 1)}>
            <ArrowLeft size={15} /> 이전 단계
          </Link>
        )}
        {frame.number < report.frames.length && (
          <Link to={path(frame.number + 1)}>
            다음 단계 <ArrowRight size={15} />
          </Link>
        )}
      </nav>
    </div>
  )
}
