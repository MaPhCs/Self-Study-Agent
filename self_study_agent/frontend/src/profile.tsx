import { Fragment, useRef, useState } from "react"
import { Check, ChevronDown, Minus } from "lucide-react"
import { Link, useParams, useSearchParams } from "react-router"
import { data, type Direction } from "./data"
import { Directions } from "./directions"
import { GoalPlanner } from "./course"
import { offlineSeed } from "./offline"
import { request, Retry, usePlanResource } from "./study"
import { Button } from "./ui/button"

const categories = ["관심사", "학습 목표", "어려움", "경험", "선호 방법", "시간 제약"]
export type Item = {
  id: string
  category: string
  text: string
  status: "draft" | "confirmed" | "excluded"
  achievement?: {
    session: string
    goal: string
    at: string
    assessments: string[]
    final_event?: string
  }
  origin: "user" | "agent"
  source: {
    role_inferred?: boolean
    context: string
    quote: string
    timestamp: string | null
    chunk_id: string
    edition: string
    offset: number
    quote_offset: number
  } | null
}
type Choice = {
  item: string
  unit: string
  title: string
  question: string
  goal: string
  reason: string
  basis: string
}
export type Profile = {
  revision: number
  finalized: boolean
  latest: number
  edition: string | null
  items: Item[]
  pending_achievements?: Item[]
  recommendations: Choice[]
  generation: { model: string | null; sources_read: number } | null
}
const profilePath = (revision: number) => "/whoami/" + revision
type Row = Pick<Item, "id" | "category" | "text" | "source"> & { included: boolean }

function WordingFields({
  row,
  update,
  pending,
}: {
  row: Row
  update: (patch: Partial<Row>) => void
  pending: boolean
}) {
  return (
    <div className="study-answer">
      <label>
        분류{" "}
        <select
          value={row.category}
          disabled={pending}
          onChange={(e) => update({ category: e.target.value })}
        >
          {categories.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
      <label>
        내용{" "}
        <textarea
          value={row.text}
          required
          maxLength={500}
          rows={2}
          disabled={pending}
          onChange={(e) => update({ text: e.target.value })}
        />
      </label>
    </div>
  )
}

function ProfileEditor({
  profile,
  readonly,
  save,
  pending,
}: {
  profile: Profile
  readonly: boolean
  save: (body: object) => Promise<void>
  pending: boolean
}) {
  const [params] = useSearchParams()
  const pendingAchievements = profile.pending_achievements ?? []
  const allItems = [...profile.items, ...pendingAchievements]
  const [rows, setRows] = useState<Row[]>(() =>
    allItems.map((item) => ({ ...item, included: item.status === "confirmed" })),
  )
  const [open, setOpen] = useState<string | null>(
    () =>
      allItems.find((i) => i.achievement && i.achievement.session === params.get("goal"))?.id ??
      null,
  )
  const originals = new Map(allItems.map((item) => [item.id, item]))
  const included = rows.filter((row) => row.included)
  const entries = rows.map((row) => {
    const old = originals.get(row.id)
    const changedText = !old || old.text !== row.text.trim() || old.category !== row.category
    return {
      id: old?.id ?? null,
      included: row.included,
      ...(changedText && { text: row.text.trim(), category: row.category }),
    }
  })
  const changed = entries.some(
    (entry) =>
      entry.text !== undefined ||
      entry.included !== (originals.get(entry.id ?? "")?.status === "confirmed"),
  )
  const ready = rows.length > 0 && rows.every((row) => row.text.trim())
  const saved = profile.finalized && !changed && !pendingAchievements.length
  function update(id: string, patch: Partial<Row>) {
    setRows((previous) => previous.map((row) => (row.id === id ? { ...row, ...patch } : row)))
  }
  function add() {
    const id = crypto.randomUUID()
    setRows((previous) => [
      ...previous,
      { id, category: "학습 목표", text: "", source: null, included: true },
    ])
    setOpen(id)
  }
  return (
    <div className="whoami">
      <section className="panel" aria-labelledby="profile-list-title">
        <div className="panel-heading">
          <h2 id="profile-list-title">항목 목록</h2>
          <span className="count">
            {profile.revision ? profile.revision + "판 · " : ""}
            {rows.length}개
          </span>
        </div>
        <p className="profile-hint">
          {readonly
            ? "저장 당시의 항목입니다. 문장을 눌러 근거를 확인하세요."
            : "문장을 누르면 근거가 열립니다. WhoAmI에 넣을 항목은 오른쪽 버튼으로 선택하세요."}
        </p>
        {pendingAchievements.length > 0 && (
          <p className="profile-hint" role="status">
            새 달성 경험 {pendingAchievements.length}건이 있습니다. 통과 근거를 검토하고 WhoAmI에
            포함할 경험을 선택하세요.
          </p>
        )}
        {rows.length > 0 ? (
          <table className="profile-table">
            <colgroup>
              <col className="number-col" />
              <col className="category-col" />
              <col />
              <col className="toggle-col" />
            </colgroup>
            <thead>
              <tr>
                {["번호", "분류", "내용", "포함 여부"].map((label) => (
                  <th scope="col" key={label}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => {
                const expanded = open === row.id
                const original = originals.get(row.id)
                const fields = (
                  <WordingFields
                    row={row}
                    update={(patch) => update(row.id, patch)}
                    pending={pending}
                  />
                )
                return (
                  <Fragment key={row.id}>
                    <tr id={"item-" + row.id}>
                      <td className="row-number">{index + 1}</td>
                      <td>{row.category}</td>
                      <td>
                        <button
                          type="button"
                          className="sentence-toggle"
                          aria-expanded={expanded}
                          aria-controls={"detail-" + row.id}
                          onClick={() => setOpen(expanded ? null : row.id)}
                        >
                          <span>{row.text.trim() || "새 문장 입력"}</span>
                          <ChevronDown size={15} aria-hidden="true" />
                        </button>
                      </td>
                      <td>
                        {readonly ? (
                          <span>
                            {original?.status === "draft"
                              ? "미선택"
                              : row.included
                                ? "포함"
                                : "제외"}
                          </span>
                        ) : (
                          <button
                            type="button"
                            role="switch"
                            aria-checked={row.included}
                            aria-label={index + 1 + "번 항목 포함"}
                            className="include-toggle"
                            disabled={pending}
                            onClick={() => update(row.id, { included: !row.included })}
                          >
                            {row.included ? <Check size={14} /> : <Minus size={14} />}{" "}
                            {row.included ? "포함" : "제외"}
                          </button>
                        )}
                      </td>
                    </tr>
                    <tr id={"detail-" + row.id} hidden={!expanded}>
                      <td colSpan={4} className="profile-evidence">
                        {expanded && (
                          <>
                            {row.source ? (
                              <>
                                <strong>
                                  {original?.origin === "user" || original?.text !== row.text
                                    ? "수정 전 초안의 근거 문장"
                                    : "에이전트가 확인한 문장"}
                                </strong>
                                <blockquote>{row.source.quote}</blockquote>
                                {row.source.role_inferred && <p>Gemini 활동 형식에서 추정한 발화자입니다. 문장을 확인해 주세요.</p>}
                                {row.source.edition === data.graph.edition && (
                                  <a
                                    className="study-link"
                                    href={
                                      "./rdf.html#" +
                                      encodeURIComponent(
                                        "urn:personal-kg:span:" +
                                          encodeURIComponent(row.source.chunk_id),
                                      )
                                    }
                                  >
                                    그래프에서 원문 보기
                                  </a>
                                )}
                              </>
                            ) : original?.achievement ? (
                              <div>
                                <strong>학습 목표 달성 근거</strong>
                                <p>{original.achievement.goal}</p>
                                <p>
                                  통과한 단계 {original.achievement.assessments.length}개{" "}
                                  {original.achievement.final_event && "· 최종 테스트 통과"} ·{" "}
                                  {new Date(original.achievement.at).toLocaleDateString("ko-KR", {
                                    timeZone: "Asia/Seoul",
                                  })}
                                </p>
                                {original.achievement.final_event && (
                                  <a
                                    className="study-link"
                                    href={
                                      "./rdf.html#" +
                                      encodeURIComponent(
                                        "urn:personal-kg:study:" +
                                          original.achievement.session +
                                          "/final-review/" +
                                          original.achievement.final_event,
                                      )
                                    }
                                  >
                                    최종 테스트 판정 보기
                                  </a>
                                )}
                                <Link
                                  className="study-link"
                                  to={"/study/" + original.achievement.session}
                                >
                                  단계별 답안과 학습 로그 보기
                                </Link>
                              </div>
                            ) : (
                              original && <p>직접 작성한 문장입니다.</p>
                            )}
                            {!readonly &&
                              (original ? (
                                <details className="fold">
                                  <summary>문장 수정</summary>
                                  {fields}
                                </details>
                              ) : (
                                <>
                                  {fields}
                                  <Button
                                    variant="ghost"
                                    disabled={pending}
                                    onClick={() => {
                                      setRows((previous) =>
                                        previous.filter((item) => item.id !== row.id),
                                      )
                                      setOpen(null)
                                    }}
                                  >
                                    작성 취소
                                  </Button>
                                </>
                              ))}
                          </>
                        )}
                      </td>
                    </tr>
                  </Fragment>
                )
              })}
            </tbody>
          </table>
        ) : (
          <p className="empty">{offlineSeed ? "직접 항목을 추가하거나 로컬 코치에서 대화로 초안을 생성하세요." : "대화에서 초안을 만들거나 직접 항목을 추가하세요."}</p>
        )}
        <div className="profile-tools">
          {!readonly && (
            <Button variant="outline" disabled={pending} onClick={add}>
              직접 항목 추가
            </Button>
          )}
          {!readonly && !offlineSeed && profile.edition !== data.graph.edition && (
            <Button disabled={pending || changed} onClick={() => void save({ action: "generate" })}>
              대화에서 초안 만들기
            </Button>
          )}
          {profile.revision > 0 && (
            <details className="profile-history">
              <summary>판본 기록</summary>
              <div className="study-buttons">
                {Array.from({ length: profile.latest }, (_, i) => i + 1)
                  .reverse()
                  .map((n) => (
                    <Link className="study-link" key={n} to={profilePath(n)}>
                      {n}판
                    </Link>
                  ))}
              </div>
            </details>
          )}
          {readonly && (
            <Link to="/whoami" className="study-link">
              현재 판 편집하기
            </Link>
          )}
        </div>
      </section>
      <section className="panel profile-summary" aria-labelledby="profile-summary-title">
        <div className="summary-heading">
          <h2 id="profile-summary-title">WhoAmI</h2>
          <span className="count" aria-live="polite">
            포함 {included.length}개
          </span>
        </div>
        {included.length ? (
          <ul>
            {included.map((row) => (
              <li key={row.id}>
                <span>{row.category}</span>
                <p>{row.text.trim() || "내용을 입력하세요."}</p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="summary-empty">포함한 항목이 없습니다.</p>
        )}
        <div className="profile-footer">
          {!readonly && !saved && (
            <Button
              disabled={pending || !ready}
              onClick={() => void save({ action: "finalize", entries })}
            >
              최종 확인
            </Button>
          )}
          <span role="status">
            {saved
              ? "최종 확인 완료 · " + profile.revision + "판"
              : readonly
                ? "저장된 " + profile.revision + "판"
                : "미리보기 · 최종 확인하면 학습 방향에 반영됩니다."}
          </span>
          {(readonly || saved) && (
            <>
              <Link className="study-link" to="/directions">추천 학습 목표 보기 →</Link>
              <Link className="study-link" to="/question">내 질문 직접 입력 →</Link>
            </>
          )}
        </div>
      </section>
      {readonly && profile.recommendations.length > 0 && (
        <section className="panel detail">
          <div className="panel-heading">
            <h3>이 판의 항목과 연결되는 학습 방향</h3>
          </div>
          <ul className="detail-body">
            {profile.recommendations.map((c) => (
              <li key={c.item + "/" + c.unit}>
                {c.title} · {c.question}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

function ProfileDetail({ revision }: { revision?: string }) {
  const {
    data: profile,
    setData,
    error,
    reload,
  } = usePlanResource<Profile>(revision ? "/whoami/" + revision : "/whoami")
  const [pending, setPending] = useState(false),
    [issue, setIssue] = useState("")
  const busy = useRef(false)
  async function save(body: object) {
    if (!profile || busy.current) return
    busy.current = true
    setPending(true)
    setIssue("")
    try {
      setData(await request<Profile>("/whoami", { revision: profile.revision, ...body }))
    } catch (e) {
      setIssue(e instanceof Error ? e.message : "저장하지 못했습니다.")
    } finally {
      busy.current = false
      setPending(false)
    }
  }
  if (error) return <Retry message={error} retry={reload} />
  if (!profile) return <p className="empty">WhoAmI를 불러오는 중…</p>
  return (
    <>
      <ProfileEditor
        key={[profile.revision, ...(profile.pending_achievements ?? []).map((i) => i.id)].join("/")}
        profile={profile}
        readonly={!!revision}
        save={save}
        pending={pending}
      />
      {pending && <p role="status">저장 중…</p>}
      {issue && (
        <Retry
          message={issue}
          retry={() => {
            setIssue("")
            reload()
          }}
        />
      )}
    </>
  )
}
export function ProfilePage() {
  const { revision } = useParams()
  return <ProfileDetail key={revision || "current"} revision={revision} />
}

export function LiveDirections({ fallback }: { fallback: Direction[] }) {
  const { data: profile, error, reload } = usePlanResource<Profile>("/whoami")
  if (error) return <Retry message={error} retry={reload} />
  if (!profile) return <p className="empty">학습 방향을 불러오는 중…</p>
  if (!profile.revision) return <Directions items={fallback} />
  return (
    <>
      <section className="hero">
        <div className="hero-copy">
          <h2>내가 확인한 학습 방향</h2>
          <p className="hero-note">
            WhoAmI {profile.revision}판에서 확인한 관심사·학습 목표·어려움과 달성 경험으로
            추천합니다.
          </p>
          <div className="study-buttons">
            <Link className="study-link" to="/whoami">
              WhoAmI 확인하기
            </Link>
            <Link className="study-link" to="/question">
              내 질문으로 시작하기
            </Link>
          </div>
        </div>
      </section>
      {!profile.recommendations.length && (
        <p className="panel empty">
          WhoAmI에 관심사나 학습 목표를 포함하고 최종 확인하면 방향을 제안합니다. 원하는 질문을 직접
          입력해도 됩니다.
        </p>
      )}
      {profile.recommendations.map((c) => (
        <section className="panel detail" key={c.item + "/" + c.unit}>
          <div className="panel-heading">
            <h3>{c.title}</h3>
          </div>
          <div className="detail-body">
            <h4>{c.question}</h4>
            {c.unit !== "question-exploration" && <p>{c.goal}</p>}
            <blockquote>{c.basis}</blockquote>
            <p>{c.reason}</p>
            <Link className="study-link" to={profilePath(profile.revision)}>
              추천 당시 WhoAmI 보기
            </Link>
            <GoalPlanner
              goal={c.unit === "question-exploration" ? c.question : c.goal}
              source={{ profile_item: c.item, profile_revision: profile.revision, unit: c.unit }}
            />
          </div>
        </section>
      ))}
    </>
  )
}
