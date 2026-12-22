import { data } from "./data"
import type { StudyCalendar } from "./calendar"
import type { Item, Profile } from "./profile"
import type { Option } from "./question"

export type OfflineSeed = {
  profiles: Profile[]
  units: { option: Option; subject: string; focus: string; direct: string }[]
  exploration: Option
  stockIntro: string
  stockUnits: string[]
}
export const offlineSeed = document.getElementById("root")?.dataset.localPlans !== "enabled"
  && "directions" in data ? data.offline : undefined

type Entry = { id: string | null; included: boolean; category?: string; text?: string }
type Brief = {
  id: string; goal: string; question?: string; profile_item?: string; profile_revision: number
  design: StudyCalendar & { outcome: string; success: string; starting_point: string; difficulty: string; profile_items: string[] }
}
type Workspace = { profiles: Profile[]; briefs: Brief[] }
const key = "self-study/offline/v1/" + location.pathname + "/" + data.graph.edition
const initial = (): Workspace => ({ profiles: [...(offlineSeed?.profiles ?? [])], briefs: [] })
let current: Workspace = initial()
export let tabStorage = false
if (offlineSeed) {
  try {
    const saved = sessionStorage.getItem(key)
    if (saved) {
      const value: Workspace = JSON.parse(saved)
      if (Array.isArray(value.profiles) && value.profiles.length && Array.isArray(value.briefs)) current = value
    }
    sessionStorage.setItem(key, JSON.stringify(current))
    tabStorage = true
  } catch { /* The workspace remains editable when a file URL has no storage access. */ }
}
function persist(next: Workspace) {
  if (tabStorage) sessionStorage.setItem(key, JSON.stringify(next))
  current = next
}
function inspect(question: string) {
  const seed = offlineSeed!
  const options: Option[] = []
  for (const rule of seed.units) {
    if (!rule.direct && ![rule.subject, rule.focus].every(p => new RegExp(p, "i").test(question))) continue
    const pattern = rule.direct || "(?:" + rule.subject + ")|(?:" + rule.focus + ")"
    const matched = [...new Set(question.match(new RegExp(pattern, "gi")) ?? [])]
    if (matched.length) options.push({ ...rule.option, matched })
  }
  const intro = question.match(new RegExp(seed.stockIntro, "i"))
  if (intro && !options.some(o => seed.stockUnits.includes(o.unit))) {
    for (const rule of seed.units.filter(r => seed.stockUnits.includes(r.option.unit))) {
      options.push({ ...rule.option, matched: intro.slice(1) })
    }
  }
  return { question, options, exploration: options.length ? undefined : seed.exploration }
}
function choices(items: Item[], previous: Profile): Profile["recommendations"] {
  return items.flatMap(item => {
    if (item.status !== "confirmed") return []
    const existing = previous.recommendations.filter(c => c.item === item.id && c.basis === item.text)
    if (item.achievement && existing.length) return existing
    if (!["관심사", "학습 목표", "어려움"].includes(item.category)) return []
    const preview = inspect(item.text)
    const options = preview.options.length ? preview.options : [{ ...preview.exploration!, title: "직접 정한 주제 탐색", question: item.text }]
    return options.map(o => ({ ...o, item: item.id, basis: item.text,
      reason: o.matched.length ? "확인한 문장의 ‘" + o.matched.join(" · ") + "’ 표현과 연결됩니다."
        : "확인한 주제로 첫 결과물과 성공 기준을 정합니다." }))
  })
}
export function offlineRequest(path: string, body?: object) {
  const profiles = current.profiles
  const latest = profiles[profiles.length - 1]
  if (path === "/whoami" && body) {
    const { revision, action, entries } = body as { revision: number; action: string; entries: Entry[] }
    if (revision !== latest.revision || action !== "finalize") throw Error("최신 WhoAmI에서 다시 확인해 주세요.")
    const items: Item[] = entries.map(entry => {
      const old = latest.items.find(i => i.id === entry.id)
      const text = (entry.text ?? old?.text ?? "").trim()
      const category = entry.category ?? old?.category
      if (!text || !category || text.length > 500 || (entry.id && !old)) throw Error("항목의 분류와 문장을 확인해 주세요.")
      return { ...old, id: old?.id ?? crypto.randomUUID(), category, text,
        status: entry.included ? "confirmed" : "excluded",
        origin: !old || entry.text !== undefined ? "user" : old.origin, source: old?.source ?? null }
    })
    const next = { ...latest, revision: revision + 1, latest: revision + 1, finalized: true,
      items, recommendations: choices(items, latest) }
    persist({ ...current, profiles: [...profiles, next] })
    return next
  }
  if (path === "/whoami") return latest
  if (path.startsWith("/whoami/")) {
    const saved = profiles.find(p => p.revision === Number(path.slice("/whoami/".length)))
    if (!saved) throw Error("해당 WhoAmI 판을 찾을 수 없습니다.")
    return { ...saved, latest: latest.revision }
  }
  if (path === "/question-options") {
    const text = (body as { question: string }).question.trim()
    if (!text || text.length > 500) throw Error("질문을 1~500자로 입력하세요.")
    return { ...inspect(text), profile_revision: latest.revision }
  }
  if (path === "/planning-context") return {
    today: new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" }).format(new Date()),
    profile_revision: latest.revision, items: latest.items.filter(i => i.status === "confirmed"),
  }
  throw Error("이 작업은 실행 중인 로컬 코치에서 이용할 수 있습니다.")
}
export function saveBrief(brief: Brief) {
  const latest = current.profiles[current.profiles.length - 1]
  if (latest.revision !== brief.profile_revision) throw Error("WhoAmI가 바뀌었습니다. 학습 조건을 다시 확인하세요.")
  persist({ ...current, briefs: [...current.briefs.filter(b => b.id !== brief.id), brief] })
}
export function savedBriefs() { return current.briefs }
