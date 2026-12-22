import { useEffect, useRef, useState } from "react"
import { createRoot } from "react-dom/client"
import { HashRouter, Link, Routes, Route, useLocation } from "react-router"
import {
  Activity,
  BookOpen,
  ChevronDown,
  ChevronRight,
  ListChecks,
  Menu,
  MessageSquare,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  UserRound,
  X,
} from "lucide-react"
import { Button } from "./ui/button"
import { Answers, Events } from "./results"
import { GraphPage } from "./graph"
import { data } from "./data"
import { Study, localPlans } from "./study"
import { Checkins } from "./checkins"
import { Directions } from "./directions"
import { ProfilePage, LiveDirections } from "./profile"
import { DirectQuestion } from "./question"
import { Journey } from "./journey"
import "./style.css"

// Locally supplied photographs are optional in the public distribution.
const textures = import.meta.glob<string>("./assets/*.jpg", { eager: true, query: "?url", import: "default" })
for (const [variable, file] of [["--prism-texture", "lights-prisms-effect-close-up"], ["--wall-texture", "urban-building-wall-shadow"]]) {
  const url = textures[`./assets/${file}.jpg`]
  if (url) document.documentElement.style.setProperty(variable, `url("${url}")`)
}

const personal = "directions" in data
const journey = "directions" in data ? data.journey : undefined
const home = journey ? "/journey" : personal ? (localPlans ? "/whoami" : "/directions") : "/answers"
const groups = journey ? [{name:"전체 시연",items:[{path:"/journey",title:"전체 학습 시연",icon:ListChecks},{path:"/graph",title:"원문 지식그래프",icon:Network}]}] : personal
  ? [
      {
        name: "내 학습",
        items: [
          ...(localPlans ? [{path: "/whoami", title: "WhoAmI", icon: UserRound}] : []),
          { path: "/directions", title: "추천 학습 목표", icon: BookOpen },
          ...(localPlans
            ? [
                { path: "/question", title: "내 질문으로 시작", icon: MessageSquare },
                { path: "/study", title: "내 학습 계획", icon: ListChecks },
              ]
            : []),
          { path: "/graph", title: "추천 근거 그래프", icon: Network },
        ],
      },
    ]
  : [
      {
        name: "코칭 기록",
        items: [
          { path: "/answers", title: "답안별 실행 결과", icon: ListChecks },
          { path: "/events", title: "실행 이벤트", icon: Activity },
        ],
      },
      { name: "학습 근거", items: [{ path: "/graph", title: "시연 지식그래프", icon: Network }] },
    ]
function Workspace() {
  const location = useLocation(),
    path = location.pathname === "/" ? home : location.pathname
  const [collapsed, setCollapsed] = useState(false),
    [mobile, setMobile] = useState(false)
  const [checkinVersion, setCheckinVersion] = useState(0)
  const drawer = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    if (mobile) drawer.current?.showModal()
    else drawer.current?.close()
  }, [mobile])
  const group = groups.find((g) => g.items.some((i) => path.startsWith(i.path))) ?? groups[0]
  const page = group.items.find((i) => path.startsWith(i.path)) ?? groups[0].items[0]
  useEffect(() => {
    document.title = page.title + " · Self-Study Agent"
  }, [page.title])
  function navigation(compact: boolean) {
    return (
      <nav aria-label="주 메뉴">
        {groups.map((g) => {
          const links = g.items.map((i) => (
            <Link
              className="navlink"
              title={i.title}
              key={i.path}
              to={i.path}
              aria-current={i === page ? "page" : undefined}
              onClick={() => setMobile(false)}
            >
              <i.icon size={18} />
              <span className={compact ? "sr-only" : ""}>{i.title}</span>
            </Link>
          ))
          return compact ? (
            <div key={g.name} className="compact-group">
              {links}
            </div>
          ) : (
            <details key={g.name} className="navgroup" open>
              <summary>
                {g.name}
                <ChevronDown size={14} />
              </summary>
              {links}
            </details>
          )
        })}
        {"directions" in data && data.hasJourney && <a className="navlink" href="./journey/" title="전체 학습 시연"><ListChecks size={18}/><span className={compact?"sr-only":""}>전체 학습 시연</span></a>}
      </nav>
    )
  }
  const brand = (
    <Link
      className="brand"
      to={home}
      onClick={() => setMobile(false)}
      aria-label="학습 코치 첫 화면"
    >
      <span className="brand-mark">
        <BookOpen size={20} />
      </span>
      <strong>Self-Study Agent</strong>
    </Link>
  )
  return (
    <div className="workspace" data-compact={collapsed}>
      <a
        className="skip"
        href="#main"
        onClick={(e) => {
          e.preventDefault()
          document.getElementById("main")?.focus()
        }}
      >
        본문으로 이동
      </a>
      <aside className="rail" id="rail">
        {brand}
        {navigation(collapsed)}
        <div className="rail-foot">
          <span className="model-light" />
          <span>
            {personal ? "그래프 추출 모델" : "채점 모델"}
            <br />
            <strong>{data.model}</strong>
          </span>
        </div>
      </aside>
      <dialog
        ref={drawer}
        className="drawer"
        onCancel={() => setMobile(false)}
        onClose={() => setMobile(false)}
        aria-label="이동 메뉴"
      >
        <div className="drawer-top">
          {brand}
          <Button
            variant="ghost"
            size="icon"
            aria-label="메뉴 닫기"
            onClick={() => setMobile(false)}
          >
            <X size={18} />
          </Button>
        </div>
        {navigation(false)}
      </dialog>
      <div className="body">
        <header className="top">
          <Button
            className="desktop-toggle"
            variant="ghost"
            size="icon"
            aria-controls="rail"
            aria-expanded={!collapsed}
            aria-label={collapsed ? "메뉴 펼치기" : "메뉴 접기"}
            onClick={() => setCollapsed(!collapsed)}
          >
            {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
          </Button>
          <Button
            className="mobile-toggle"
            variant="ghost"
            size="icon"
            aria-label="메뉴 열기"
            onClick={() => setMobile(true)}
          >
            <Menu />
          </Button>
          <h1>{page.title}</h1>
          <span className="crumb">
            {group.name}
            <ChevronRight size={12} />
            {page.title}
          </span>
        </header>
        <main id="main" tabIndex={-1}>
          {personal && localPlans && <Checkins version={checkinVersion} />}
          <Routes>
            {"directions" in data ? (
              <>
                <Route path="/" element={journey ? <Journey report={journey}/> : localPlans ? <ProfilePage/> : <Directions items={data.directions} />} />
                {journey && <Route path="/journey/:step?" element={<Journey report={journey}/>}/>}
                {localPlans && <Route path="/whoami/:revision?" element={<ProfilePage/>}/>}
                {localPlans && (
                  <Route
                    path="/question"
                    element={<DirectQuestion directions={data.directions} />}
                  />
                )}
                {localPlans && (
                  <Route
                    path="/study/:session?"
                    element={<Study onChange={() => setCheckinVersion((v) => v + 1)} />}
                  />
                )}
                <Route path="/directions/:unit?" element={localPlans ? <LiveDirections fallback={data.directions}/> : <Directions items={data.directions} />} />
              </>
            ) : (
              <>
                <Route path="/" element={<Answers />} />
                <Route path="/answers" element={<Answers />} />
                <Route path="/answers/:session/:id" element={<Answers />} />
                <Route path="/events" element={<Events />} />
              </>
            )}
            <Route path="/graph/:id?" element={<GraphPage />} />
            <Route
              path="*"
              element={
                <p>
                  이 화면을 찾을 수 없습니다. <Link to="/">첫 화면으로 이동</Link>
                </p>
              }
            />
          </Routes>
        </main>
      </div>
    </div>
  )
}
createRoot(document.getElementById("root")!).render(
  <HashRouter>
    <Workspace />
  </HashRouter>,
)
