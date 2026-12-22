import type { OfflineSeed } from "./offline"
import type { JourneyReport } from "./journey"
export type Source = {
  profile_revision?: number
  quote: string
  role: string
  chunk_id?: string
  timestamp?: string
  conversation_id?: string
  edition?: string
  origin?: string
  matched_terms?: string[]
}
export type Exercise = {
  task_id?: string
  question: string
  stage: number
  orders?: Record<string, number[]>
  minutes?: number
  date?: string
  rubric?: string[]
}
export type Result = {
  action: string
  reason: string
  status?: string
  card: Exercise | null
  checks?: { criterion: string; status: string; quote: string }[]
}
export type Answer = {
  session: string
  id: string
  task: string
  at: string
  revision: number
  attempt: number
  answer: string
  source: Source
  exercise: Exercise
  result: Result
  assessment: { model: string; tools: string[]; denominator_quote: string }
}
export type RecordEvent = {
  key: string
  action?: string
  reason?: string
  status?: string
  card?: Exercise
  question?: string
  revision?: number
  goal?: string
  schedule?: { days: number; planned_minutes: number }
}
export type GraphNode = {
  id: string
  kind: string
  label?: string
  detail?: string
  role?: string
  category?: string
  date?: string
  timestamp?: string
  preview?: string
  length?: number
}
export type Edge = { source: string; target: string; predicate: string; chunk_id?: string }
export type Replay = {
  handout?: boolean
  answers: Answer[]
  recommendation: { question: string; source: Source }
  model: string
  events: RecordEvent[]
  graph: {
    nodes: GraphNode[]
    edges: Edge[]
    excerpts: Record<string, { text: string; role: string; length: number }>
    edition: string
    rdfExplorer?: boolean
    conforms: boolean
    violations: number
  }
}
export type Direction = {
  unit: string
  preparation?: string
  title: string
  question: string
  goal: string
  first_task: string
  rubric: string[]
  reason: string
  source: Source & { chunk_id: string; edition: string; timestamp: string }
}
export type Personal = Pick<Replay, "graph" | "model" | "handout"> & { directions: Direction[]; journey?: JourneyReport; hasJourney?: boolean; offline?: OfflineSeed; apiFeedback?: boolean }
export const data: Replay | Personal = JSON.parse(
  document.getElementById("replay-data")!.textContent!,
)
export function replayData(): Replay {
  if ("directions" in data) throw new Error("시연 화면은 시연 파일에서 열어 주세요.")
  return data
}
export const kindNames: Record<string, string> = {
  actor: "발화자",
  statement: "추출 기록",
  message: "원문 발언",
  conversation: "대화",
  topic: "학습 주제",
  concept: "개념",
}
export const relationNames: Record<string, string> = {
  supported_by: "원문 근거",
  authored_by: "작성자",
  in_conversation: "소속 대화",
  requested: "요청",
  discusses_topic: "대화 주제",
  mentions_topic: "언급한 주제",
  names_concept: "공통 개념",
  mentions_concept: "언급한 개념",
}
export const caseNames: Record<string, string> = {
  correct: "정답",
  partial: "부분 답안",
  wrong: "오답",
  rejected: "거절",
}
export const actionNames: Record<string, string> = {
  advance: "다음 단계",
  clarify: "확인 질문",
  review: "보완 과제",
  silent: "추가 카드 없음",
  "check-in": "일정 확인",
}
export const stateNames: Record<string, string> = {
  draft: "계획 초안",
  active: "진행 중",
  final: "최종 점검 중",
  completed: "학습 완료",
  rejected: "계획 종료",
}
export const checkNames: Record<string, string> = {
  met: "충족",
  missing: "근거 부족",
  contradicted: "보완",
  unverified: "미확인",
}
export function actionLabel(r: Result) {
  if (r.status === "final" && r.action === "advance") return "단계 점검 통과"
  return r.status === "completed" && r.action === "advance"
    ? "학습 완료"
    : (actionNames[r.action] ?? r.action)
}
export function nodeTitle(n: GraphNode) {
  return (
    n.label ||
    (n.kind === "message" ? (n.role === "user" ? "학습자" : "ChatGPT") + "의 발언" : n.id)
  )
}
export function evidenceNode(source: Source) {
  if (source.edition && source.edition !== data.graph.edition) return undefined
  return (
    source.chunk_id &&
    data.graph.edges.find((e) => e.predicate === "supported_by" && e.chunk_id === source.chunk_id)
      ?.target
  )
}
export function answerPath(a: Answer) {
  return "/answers/" + encodeURIComponent(a.session) + "/" + encodeURIComponent(a.id)
}
