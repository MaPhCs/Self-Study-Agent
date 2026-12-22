import { useEffect, useRef, useState } from "react"
import { Link, useNavigate, useParams } from "react-router"
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  CheckCheck,
  ChevronRight,
  FileText,
  GitBranch,
  MessageSquare,
  Network,
  Search,
  UserRound,
} from "lucide-react"
import {
  data,
  evidenceNode,
  kindNames,
  nodeTitle,
  relationNames,
  type Edge,
  type GraphNode,
} from "./data"

const { graph } = data
const byId = new Map(graph.nodes.map((n) => [n.id, n]))
const icons = {
  statement: FileText,
  message: MessageSquare,
  actor: UserRound,
  topic: BookOpen,
  conversation: MessageSquare,
}
function Icon({ kind }: { kind: string }) {
  const Glyph = icons[kind as keyof typeof icons] ?? GitBranch
  return <Glyph size={15} />
}
const nodePath = (id: string) => "/graph/" + encodeURIComponent(id)
function NetworkMap({ selected }: { selected: GraphNode }) {
  const viewport = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = viewport.current
    const active = el?.querySelector("[aria-current=true]")
    if (!el || !active) return
    const box = el.getBoundingClientRect()
    const item = active.getBoundingClientRect()
    if (item.left < box.left || item.right > box.right) {
      el.scrollLeft += (item.left + item.right - box.left - box.right) / 2
    }
  }, [selected.id])
  const groups = [["statement"], ["message"], ["actor", "conversation"], ["topic", "concept"]]
  const columns = groups.map((types) => graph.nodes.filter((n) => types.includes(n.kind)))
  const rest = graph.nodes.filter((n) => !groups.flat().includes(n.kind))
  if (rest.length) columns.push(rest)
  const occupied = columns.filter((nodes) => nodes.length)
  const width = Math.max(660, occupied.length * 188),
    height = Math.max(320, ...occupied.map((nodes) => nodes.length * 106 + 35))
  const places = new Map(
    occupied.flatMap((col, i) =>
      col.map(
        (n, j) =>
          [
            n.id,
            {
              x: (width * (i + 0.5)) / occupied.length,
              y: (height * (j + 1)) / (col.length + 1),
            },
          ] as const,
      ),
    ),
  )
  const nodeWidth = width / occupied.length - 42
  function curve(e: Edge) {
    const a = places.get(e.source)!,
      b = places.get(e.target)!
    const side = b.x >= a.x ? 1 : -1,
      horizontal = a.x !== b.x
    const x1 = a.x + (horizontal ? (side * nodeWidth) / 2 : 0),
      x2 = b.x - (horizontal ? (side * nodeWidth) / 2 : 0)
    const y1 = a.y + (horizontal ? 0 : Math.sign(b.y - a.y) * 33),
      y2 = b.y - (horizontal ? 0 : Math.sign(b.y - a.y) * 33)
    if (Math.abs(b.x - a.x) > (width / occupied.length) * 1.5)
      return `M${x1},${y1} C${x1},10 ${x2},10 ${x2},${y2}`
    return `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`
  }
  const touches = (e: Edge) => e.source === selected.id || e.target === selected.id
  return (
    <div
      ref={viewport}
      className="network-scroll"
      role="region"
      tabIndex={0}
      aria-label="그래프 연결 지도. 작은 화면에서는 좌우로 이동할 수 있습니다."
    >
      <div className="network-map" style={{ aspectRatio: width + "/" + height, minWidth: width }}>
        <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
          <defs>
            {[
              ["line", "#879396"],
              ["active", "#296e6d"],
            ].map(([id, color]) => (
              <marker
                key={id}
                id={id}
                viewBox="0 0 8 8"
                markerWidth="7"
                markerHeight="7"
                refX="7.4"
                refY="4"
                orient="auto"
              >
                <path d="M0 0L8 4L0 8Z" fill={color} />
              </marker>
            ))}
          </defs>
          {[...graph.edges]
            .sort((a, b) => Number(touches(a)) - Number(touches(b)))
            .map((e, i) => (
              <path
                key={i}
                d={curve(e)}
                fill="none"
                stroke={touches(e) ? "#296e6d" : "#a6b0b4"}
                strokeWidth={touches(e) ? 2 : 1.2}
                markerEnd={touches(e) ? "url(#active)" : "url(#line)"}
              />
            ))}
        </svg>
        {graph.nodes.map((n) => {
          const p = places.get(n.id)!
          return (
            <Link
              key={n.id}
              className={"map-node " + n.kind}
              aria-current={n.id === selected.id ? "true" : undefined}
              to={nodePath(n.id)}
              title={nodeTitle(n)}
              style={{
                left: (100 * p.x) / width + "%",
                top: (100 * p.y) / height + "%",
                width: (100 * nodeWidth) / width + "%",
              }}
            >
              <small>
                <Icon kind={n.kind} />
                {kindNames[n.kind] ?? n.kind}
              </small>
              <strong>{nodeTitle(n)}</strong>
            </Link>
          )
        })}
      </div>
    </div>
  )
}
function NodeDetail({ node }: { node: GraphNode }) {
  const adjacent = graph.edges.filter((e) => e.source === node.id || e.target === node.id)
  const citations = Array.from(
    new Set(
      adjacent
        .filter((e) => e.predicate === "supported_by")
        .map((e) => e.chunk_id)
        .filter((x): x is string => !!x),
    ),
  )
  return (
    <section className="panel node-detail">
      <div className="panel-heading">
        <h3>선택한 노드</h3>
        <Icon kind={node.kind} />
      </div>
      <div className="detail-body">
        <div className="overline">{kindNames[node.kind] ?? node.kind}</div>
        <h3>{nodeTitle(node)}</h3>
        {(node.date || node.timestamp) && (
          <small>{(node.date ?? node.timestamp)?.slice(0, 10)}</small>
        )}
        {node.detail && <p>{node.detail}</p>}
        {node.preview && !citations.some((id) => graph.excerpts[id]) && (
          <div>
            <h4>원문 발언 · {node.role === "user" ? "학습자" : "ChatGPT"}</h4>
            <blockquote>
              {node.preview}
              {[...node.preview].length < (node.length ?? 0) ? "…" : ""}
            </blockquote>
          </div>
        )}
        {citations.map((id) => {
          const ex = graph.excerpts[id]
          return ex ? (
            <div key={id}>
              <h4>원문 근거 · {ex.role === "user" ? "학습자" : "ChatGPT"}</h4>
              <blockquote>
                {ex.text}
                {[...ex.text].length < ex.length ? "…" : ""}
              </blockquote>
            </div>
          ) : null
        })}
        <h4>연결된 노드 · {adjacent.length}</h4>
        <ul className="neighbors">
          {adjacent.map((e, i) => {
            const out = e.source === node.id,
              other = byId.get(out ? e.target : e.source)!
            return (
              <li key={i}>
                <Link to={nodePath(other.id)}>
                  <small>
                    {out ? <ArrowRight size={13} /> : <ArrowLeft size={13} />}{" "}
                    {out ? "나가는" : "들어오는"} · {relationNames[e.predicate] ?? e.predicate}
                  </small>
                  <strong>{nodeTitle(other)}</strong>
                </Link>
              </li>
            )
          })}
        </ul>
        <details className="fold">
          <summary>근거 식별자</summary>
          <p>노드 ID</p>
          <code>{node.id}</code>
          {citations.map((id) => (
            <p key={id}>
              원문 구간 ID <code>{id}</code>
            </p>
          ))}
        </details>
      </div>
    </section>
  )
}
export function GraphPage() {
  const { id } = useParams(),
    nav = useNavigate()
  const [query, setQuery] = useState("")
  const origin = "directions" in data ? data.directions[0]?.source : data.recommendation.source
  const selected =
    (id && byId.get(id)) || byId.get((origin && evidenceNode(origin)) || "") || graph.nodes[0]
  const matches = graph.nodes.filter((n) =>
    (nodeTitle(n) + " " + (kindNames[n.kind] ?? n.kind) + " " + n.id)
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  )
  return (
    <>
      <div className="page-title">
        <span className="overline">
          <Network size={15} /> 학습 근거
        </span>
        <h2>{"directions" in data ? "추천 근거 그래프" : "시연 지식그래프"}</h2>
        {graph.rdfExplorer && (
          <a
            className="study-link"
            href={
              "./rdf.html" +
              (selected
                ? "#" +
                  encodeURIComponent("urn:personal-kg:node:" + encodeURIComponent(selected.id))
                : "")
            }
          >
            선택한 노드에서 전체 RDF 탐색 <ArrowRight size={15} />
          </a>
        )}
      </div>
      <div className="graph-grid">
        <section className="panel map-panel">
          <div className="panel-heading">
            <h3>연결 지도</h3>
            <span className="count">
              노드 {graph.nodes.length} · 관계 {graph.edges.length}
            </span>
          </div>
          <div className="find">
            <label>
              <Search size={15} />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                type="search"
                placeholder="이름, 유형 또는 ID 검색"
                aria-label="노드 검색"
              />
            </label>
            <span className="validation">
              <CheckCheck size={15} />
              {graph.conforms ? "SHACL 통과" : "SHACL 위반"}
            </span>
          </div>
          {query.trim() && (
            <ul className="matches" aria-label="검색 결과">
              {matches.length ? (
                matches.map((n) => (
                  <li key={n.id}>
                    <button
                      onClick={() => {
                        nav(nodePath(n.id))
                        setQuery("")
                      }}
                    >
                      {nodeTitle(n)} <ChevronRight size={13} />
                    </button>
                  </li>
                ))
              ) : (
                <li>일치하는 노드가 없습니다.</li>
              )}
            </ul>
          )}
          {selected && <NetworkMap selected={selected} />}
          <div className="map-key">
            <span>
              <i />
              선택한 노드의 관계
            </span>
            <span>화살표는 관계의 방향을 표시합니다.</span>
          </div>
          <details className="fold graph-validation">
            <summary>RDF 검증 기록</summary>
            <p>SHACL 위반 {graph.violations}건 · RDF 판</p>
            <code>{graph.edition}</code>
          </details>
        </section>
        {selected && <NodeDetail key={selected.id} node={selected} />}
      </div>
    </>
  )
}
