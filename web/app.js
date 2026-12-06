// 혼디 웹 화면: 서버(/api)에서 받은 결과를 디자인 시스템 PRD의 컴포넌트로 그린다.
// 모든 글자는 escape 후에 넣는다 (검색 결과·모델 답은 외부 내용이다).
(() => {
  const $ = (sel) => document.querySelector(sel);
  // 기기 번호: 로그인이 없는 MVP에서 '같은 사람'을 구분 (내 대기와 매칭되거나 내가 연 모임에 신청하지 않게).
  // 저장이 막힌 환경이면 이번 화면에서만 쓴다. 서버로는 /api 요청 머리말로만 보낸다.
  const CLIENT_ID = (() => {
    const make = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12));
    try { let v = localStorage.getItem("hondi_client"); if (!v) { v = make(); localStorage.setItem("hondi_client", v); } return v; }
    catch { return make(); }
  })();
  const rawFetch = window.fetch.bind(window);
  const fetch = (url, opt = {}) => {
    if (typeof url === "string" && url.startsWith("/api/")) opt = { ...opt, headers: { ...(opt.headers || {}), "X-Hondi-Client": CLIENT_ID } };
    return rawFetch(url, opt);
  };
  const log = $("#log");
  const form = $("#form");
  const input = $("#text");
  const sendBtn = $("#send");
  let sessionId = null;
  let busy = false;
  // 혼디가 대신한 일: 한 번의 요청(첫 문장)부터 완료까지 모은다 → 완료 화면 숫자
  let work = { secs: 0, turns: 0, agents: new Set(), searches: 0 };
  let lastPhase = null;
  let lastKit = "";      // 진행안·모집글: Google 확인 카드(미리보기)와 완료 대시보드에서 보여 줌
  let shown = {};
  let fbShown = false;   // 결과 평가 막대는 대화마다 한 번만        // 이번 턴에 이미 그린 카드 (중간 결과로 먼저 그린 것은 다시 그리지 않음)

  // ── 진행 단계 (C-03) ─────────────────────────────
  const STEP_OF = {
    profile: 0, explore: 1, explore_meetups: 1, explore_events: 1, explore_places: 1, organize: 1,
    search_suggestions: 1, matching: 2, hondi: 3, schedule: 4, meeting: 5, calendar_report: 5,
  };
  const steps = [...document.querySelectorAll("#steps li")];
  const bars = [...document.querySelectorAll(".sm-bar i")];
  const ICON = { run: "progress_activity", done: "check_circle", wait: "touch_app", "": "radio_button_unchecked" };
  function setStep(i, state) {
    const li = steps[i];
    if (!li) return;
    li.classList.remove("run", "done", "wait");
    if (state) li.classList.add(state);
    li.querySelector(".st").textContent = { run: "진행", done: "완료", wait: "확인 필요", "": "대기" }[state || ""];
    li.querySelector(".ic").textContent = ICON[state || ""];
    if (bars[i]) bars[i].className = state || "";
    syncMobile();
  }
  let stopNote = "";   // 흐름이 일부러 멈춘 이유 (사람이 모자라 대기 등). 있으면 폰 진행 표시에 '멈춘 게 아니라 끝'임을 보여 준다
  function syncMobile() {   // 폰: "현재 단계 이름 + N / 6"
    const done = steps.filter((li) => li.classList.contains("done")).length;
    const cur = steps.find((li) => li.classList.contains("wait")) || steps.find((li) => li.classList.contains("run"));
    const label = $("#sm-label");
    label.classList.toggle("wait", !!(cur && cur.classList.contains("wait")) || !!stopNote);
    label.textContent = !cur && stopNote ? stopNote : cur ? `${+cur.dataset.step + 1}. ${cur.querySelector(".name").textContent}${cur.classList.contains("wait") ? " · 답을 기다려요" : " 중…"}`
      : done === 6 ? "모임이 캘린더에 등록됐어요" : done ? `${done}단계까지 끝났어요` : "시작 전";
    $("#sm-count").textContent = `${done} / 6`;
    // PC: 전체 진행 막대 (진행 중인 단계는 반 칸 채움, 흐르는 효과)
    const running = steps.some((li) => li.classList.contains("run"));
    const fill = $("#track-fill");
    if (fill) { fill.style.width = `${Math.min(100, ((done + (running ? 0.5 : 0)) / 6) * 100)}%`; fill.classList.toggle("idle", !running); }
  }
  function resetSteps() { stopNote = ""; steps.forEach((_, i) => setStep(i, "")); }
  function markUpTo(i) { for (let k = 0; k < i; k++) setStep(k, "done"); setStep(i, "run"); }

  // ── 에이전트 작업 보기 (평가 B: 역할·도구·흐름을 화면으로) ──────
  const AGENTS = {
    discover: { name: "라우터", kind: "코드", role: "새 요청으로 판단, 찾기 흐름 시작" },
    hondi: { name: "라우터", kind: "코드", role: "승인·선택을 확인하고 다음 흐름 결정" },
    profile: { name: "프로필", kind: "모델", role: "문장에서 관심사·지역·시간 추출" },
    explore_meetups: { name: "탐색 · 정기 모임", kind: "모델+검색", role: "Google 검색 근거로 정기 모임 찾기" },
    explore_events: { name: "탐색 · 행사", kind: "모델+검색", role: "Google 검색 근거로 행사 찾기" },
    explore_places: { name: "탐색 · 장소", kind: "모델+검색", role: "Google 검색 근거로 모임 장소 찾기" },
    organize: { name: "정리", kind: "모델+코드", role: "출처 번호로 고르고, 코드가 출처·날짜·지역 필터" },
    search_suggestions: { name: "검색 추천", kind: "코드", role: "Google 검색 추천 위젯 붙이기" },
    matching: { name: "매칭", kind: "모델+MCP", role: "참가자 MCP로 사람 모으기 (조건 완화는 코드 규칙)" },
    schedule: { name: "일정 맞추기", kind: "코드+MCP", role: "Calendar MCP로 빈 시간 조회, 최대 5번 계산 (모델 없음)" },
    meeting: { name: "모임 설계", kind: "모델+MCP", role: "SKILL.md로 진행안·모집글, 캘린더 등록 요청" },
    calendar_report: { name: "등록 결과", kind: "코드", role: "실제 응답으로 결과 카드 작성" },
  };
  // 흐름 순서 (배열은 동시에 도는 단계)
  const FLOW = ["discover", "hondi", "profile", ["explore_meetups", "explore_events", "explore_places"],
    "organize", "search_suggestions", "matching", "schedule", "meeting", "calendar_report"];

  const SHOW_AGENTS = new URLSearchParams(location.search).has("agents");
  function timelineCard(tl, total) {
    const rows = []; let prevEnd = 0;
    for (const stage of FLOW) {
      const group = (Array.isArray(stage) ? stage : [stage]).filter((a) => tl[a]);
      if (!group.length) continue;
      let end = prevEnd;
      group.forEach((a) => { const e = Math.max(tl[a].last, prevEnd); rows.push({ a, start: prevEnd, end: e, par: group.length > 1 }); end = Math.max(end, e); });
      prevEnd = end;
    }
    const work = rows.filter((r) => !["discover", "hondi"].includes(r.a) || rows.length === 1);
    if (work.length < 2) return null;
    const span = Math.max(total, prevEnd, 0.1);
    const lines = rows.map((r) => {
      const ag = AGENTS[r.a]; const left = (r.start / span) * 100; const width = Math.max(((r.end - r.start) / span) * 100, 1.2);
      return `<div class="tl-row"><div class="tl-name"><b>${esc(ag.name)}</b><span class="badge${/모델/.test(ag.kind) ? "" : " demo"}">${esc(ag.kind)}</span>${r.par ? '<span class="badge warn">동시</span>' : ""}
        <span class="muted">${esc(ag.role)}</span></div>
        <div class="tl-track" aria-hidden="true"><i style="left:${left.toFixed(1)}%;width:${width.toFixed(1)}%"></i></div>
        <span class="tl-sec">${r.end.toFixed(1)}초</span></div>`;
    }).join("");
    const n = new Set(rows.map((r) => AGENTS[r.a].name)).size;
    return el(`<details class="card timeline"><summary><span class="ms" aria-hidden="true">account_tree</span>에이전트 작업 보기 · ${n}개 단계 · ${total.toFixed(1)}초</summary>
      <p class="muted">어느 에이전트가 무엇을 맡았는지, 언제 끝났는지예요. 막대는 대략의 작업 구간이에요.</p>${lines}</details>`);
  }

  // ── 안전한 글자 처리 ─────────────────────────────
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const safeUrl = (u) => { try { const x = new URL(u); return ["http:", "https:"].includes(x.protocol) ? x.href : ""; } catch { return ""; } };
  function md(text) { // 아주 작은 마크다운: **굵게**, [글](주소), 목록, 줄바꿈
    const lines = esc(text).split(/\n/);
    let html = "", inList = false;
    for (let line of lines) {
      line = line.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
        .replace(/\\([\[\]_*])/g, "$1")
        .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, (m, t, u) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`);
      const hd = line.match(/^\s*#{1,6}\s+(.*)$/);   // 마크다운 제목은 기호 없이 굵은 줄로
      if (hd) { if (inList) { html += "</ul>"; inList = false; } html += `<p><b>${hd[1]}</b></p>`; continue; }
      const li = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/);
      if (li) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${li[1]}</li>`; continue; }
      if (inList) { html += "</ul>"; inList = false; }
      if (line.trim()) html += `<p>${line}</p>`;
    }
    if (inList) html += "</ul>";
    return html;
  }
  function el(html) { const d = document.createElement("div"); d.innerHTML = html.trim(); return d.firstElementChild; }

  // 안전: 모임 안의 사람 목록 + 신고(모두) · 내보내기(모임장만). 판단과 기록은 서버 코드가 한다.
  const REPORT_REASONS = [["sales", "영업·홍보·투자 권유"], ["recruit", "종교·단체 가입 권유"], ["contact", "불편한 연락·만남 요구"],
    ["offtopic", "모임 목적과 다른 행동"], ["etc", "기타"]];
  function safetyBox(meetingId, members, isHost, done) {
    if (!members || !members.length) return null;
    const box = el(`<div class="safety-box"><p class="muted"><span class="ms" aria-hidden="true">shield_person</span>
      함께하는 분 · 모임 목적과 다른 행동(영업·권유·불편한 연락 등)이 있으면 신고해 주세요.${isHost ? " 모임장은 내보낼 수도 있어요." : ""}
      서로 다른 두 분에게 신고되면 혼디의 참여 신청·매칭에서 빠져요.</p><ul class="safety-list"></ul></div>`);
    const ul = box.querySelector("ul");
    members.forEach((p) => {
      const li = el(`<li><span>${esc(p.name)}</span>
        <button type="button" class="ghost small rep">신고</button>${isHost && !p.host ? '<button type="button" class="ghost small kick">내보내기</button>' : ""}
        <div class="safety-form" hidden><select aria-label="신고 이유">${REPORT_REASONS.map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select>
        <label class="also" hidden><input type="checkbox" checked> 신고도 함께 남기기</label>
        <button type="button" class="btn-secondary small send">보내기</button><button type="button" class="ghost small x">취소</button></div></li>`);
      const form = li.querySelector(".safety-form");
      let mode = "report";
      const open = (m) => { mode = m; form.hidden = false; li.querySelector(".also").hidden = m !== "kick"; };
      li.querySelector(".rep").addEventListener("click", () => open("report"));
      const k = li.querySelector(".kick"); if (k) k.addEventListener("click", () => open("kick"));
      li.querySelector(".x").addEventListener("click", () => { form.hidden = true; });
      li.querySelector(".send").addEventListener("click", async (ev) => {
        ev.target.disabled = true;
        const reason = form.querySelector("select").value;
        const withReport = mode === "report" || form.querySelector(".also input").checked;
        try {
          const r = await fetch("/api/meetings/" + encodeURIComponent(meetingId) + "/" + mode,
            { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: p.key, reason: withReport ? reason : "" }) });
          const j = await r.json();
          toast(j.ok ? (mode === "kick" ? `${p.name} 님을 모임에서 내보냈어요. 이 모임에는 다시 신청할 수 없어요.` : "신고를 접수했어요. 신고한 사실은 상대에게 알리지 않아요.")
            : "처리하지 못했어요. 이미 모임에서 빠진 분일 수 있어요.");
        } catch { toast("처리하지 못했어요. 잠시 뒤 다시 눌러 주세요."); }
        if (done) done();
      });
      ul.appendChild(li);
    });
    return box;
  }
  function add(node) {
    log.appendChild(node);
    // 버튼이 있는 카드(승인·Google 확인·결과)는 아래쪽 버튼까지 보이게, 나머지는 위쪽이 보이게
    const hasAction = node.matches && (node.matches(".card.approve, .card.ok, .card.fail") || node.querySelector("button"));
    node.scrollIntoView({ behavior: "smooth", block: hasAction ? "end" : "start" });
    return node;
  }

  const PLACEHOLDER = input.placeholder;
  function startMode(on) {
    document.body.classList.toggle("started", on);
    sendBtn.querySelector(".t").textContent = on ? "보내기" : "같이 할 사람 찾기";
    sendBtn.querySelector(".ms").textContent = on ? "arrow_upward" : "auto_awesome";
    sendBtn.setAttribute("aria-label", on ? "보내기" : "같이 할 사람 찾기");
    input.rows = on ? 1 : 3;
    input.placeholder = on ? "답이나 새로 찾을 모임을 적어 주세요" : PLACEHOLDER;
    fitInput(); syncSend();
  }
  // 대화 중 입력창: 글 길이에 맞춰 높이를 늘리고(최대 5줄), 비어 있으면 보내기 버튼을 흐리게
  function fitInput() {
    if (!document.body.classList.contains("started")) { input.style.height = ""; return; }
    input.style.height = "40px"; input.style.height = Math.min(input.scrollHeight, 132) + "px";
  }
  function syncSend() { sendBtn.disabled = busy || (document.body.classList.contains("started") && !input.value.trim()); }
  input.addEventListener("input", () => { fitInput(); syncSend(); });

  // 시연 녹화용: 주소에 ?demo=1 을 붙이면 입력창을 누를 때 예시 문장이 한 글자씩 써진다 (보내기는 직접 누름)
  if (new URLSearchParams(location.search).has("demo")) {
    let typing = false, typedOnce = false;   // 한 번만: 모임을 만든 뒤 입력창을 다시 눌러도 또 써지지 않게
    const typeDemo = () => {
      if (typing || typedOnce || input.value || document.body.classList.contains("started")) return;
      typing = true; typedOnce = true;
      const text = input.placeholder.replace(/^예:\s*/, "");
      let i = 0;
      const step = () => {
        if (i >= text.length) { typing = false; return; }
        const ch = text[i++];
        input.value += ch; input.dispatchEvent(new Event("input"));
        setTimeout(step, /[,.]/.test(ch) ? 90 : ch === " " ? 22 : 16 + Math.random() * 12);
      };
      setTimeout(step, 120);
    };
    input.addEventListener("focus", typeDemo);
    input.addEventListener("click", typeDemo);
  }

  // ── 캘린더 연결 상태 (머리말 배지) ───────────────────
  const CAL_HOME = "https://calendar.google.com/calendar/r";
  async function checkCalendar() {
    const b = $("#cal-badge");
    try {
      const r = await fetch("/api/status");
      const j = await r.json();
      b.hidden = false;
      b.href = CAL_HOME;
      b.classList.toggle("on", !!j.calendar); b.classList.toggle("off", !j.calendar);
      b.querySelector(".t").textContent = j.calendar ? "Google 캘린더 연결됨" : "캘린더 연결 안 됨";
      b.setAttribute("aria-label", (j.calendar ? "Google 캘린더 연결됨" : "캘린더 연결 안 됨") + " · Google 캘린더 열기");
    } catch { b.hidden = true; }
  }
  checkCalendar();
  // 아이콘 글꼴이 실제로 오면 그때 아이콘을 보인다 (못 오면 아이콘 없이 글자만)
  if (document.fonts && document.fonts.load) {
    document.fonts.load('18px "Material Symbols Outlined"', "check_circle").then((f) => { if (f.length) document.documentElement.classList.add("icons-ready"); }).catch(() => {});
  }

  // ── 서버 호출 ───────────────────────────────────
  async function ensureSession() {
    if (sessionId) return sessionId;
    const r = await fetch("/api/session", { method: "POST" });
    if (r.status === 429) throw new Error("rate");
    if (!r.ok) throw new Error("session");
    sessionId = (await r.json()).session_id;
    return sessionId;
  }

  async function send(text, { echo = true, profile = null } = {}) {
    if (busy || !text.trim()) return;
    busy = true; sendBtn.disabled = true; liveDot(true);
    startMode(true);
    if (echo) add(el(`<div class="bubble-user">${esc(text)}</div>`));
    // 지금 하는 일을 단계에 맞춰 보여 준다 (예: '같이 할 사람을 모으는 중이에요…')
    const DOING = ["원하는 모임을 정리하는 중이에요… ", "주변 모임과 장소를 찾는 중이에요… ", "같이 할 사람을 모으는 중이에요… ",
      "확인하는 중이에요… ", "모두 되는 시간을 맞추는 중이에요… ", "캘린더에 모임을 등록하는 중이에요… "];
    const first = text === "진행" ? DOING[4] : /^\d+$/.test(text.trim()) ? DOING[5] : "같이 할 사람을 찾는 중이에요… ";
    const status = add(el(`<p class="status" role="status"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span><span class="st">${first}<span class="sec">0</span>초</span></p>`));
    const stText = status.querySelector(".st").firstChild;   // 바뀌는 안내 문장 (점은 따로 두어 글자 빛 효과가 깨지지 않게)
    const t0 = Date.now();
    if (!document.body.classList.contains("was-started")) { work = { secs: 0, turns: 0, agents: new Set(), searches: 0, first: text }; document.body.classList.add("was-started"); }
    work.turns++;
    const timer = setInterval(() => { status.querySelector(".sec").textContent = Math.round((Date.now() - t0) / 1000); }, 1000);
    const seen = new Set();
    const tl = {};   // 에이전트별 처음·마지막으로 보인 시각(초) → 작업 타임라인
    shown = {};
    try {
      await ensureSession();
      const r = await fetch("/api/message", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(profile ? { session_id: sessionId, text, profile } : { session_id: sessionId, text }),
      });
      if (r.status === 429) { const j = await r.json().catch(() => ({})); add(banner("warn", j.message || "지금 사용하는 분이 많아요. 잠시 뒤 다시 시도해 주세요.")); showLastAction(); return; }
      if (r.status === 404) {
        sessionId = null;
        if (fallbackText) { const t = fallbackText; fallbackText = ""; add(banner("warn", "예전 대화가 만료돼서 같은 조건으로 다시 찾을게요.")); setTimeout(() => send(t), 0); return; }
        add(banner("warn", "대화가 만료됐어요. 처음부터 다시 시작해 주세요.")); return;
      }
      if (!r.ok || !r.body) throw new Error("http " + r.status);
      const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl); buf = buf.slice(nl + 1);
          if (!line.trim()) continue;
          const msg = JSON.parse(line);
          if (msg.type === "queue") stText.textContent = `다른 분의 요청을 처리하는 중이에요. 앞에 ${msg.ahead}명, 차례가 되면 바로 시작해요… `;
          if (msg.type === "step" && msg.author in STEP_OF && STEP_OF[msg.author] !== 3) { status.dataset.q = "0"; stText.textContent = DOING[STEP_OF[msg.author]]; }
          else if (msg.type === "step" && status.dataset.q !== "0") { status.dataset.q = "0"; stText.textContent = first; }
          if (msg.type === "step" && msg.author in AGENTS) {
            const t = (Date.now() - t0) / 1000;
            tl[msg.author] = tl[msg.author] || { first: t, last: t }; tl[msg.author].last = t;
            if (msg.author === "discover" && work.turns > 1) { work = { secs: 0, turns: 1, agents: new Set(), searches: 0, first: text }; }   // 대화 중 새 요청: 처음부터 다시 센다
            work.agents.add(msg.author);
          }
          if (msg.type === "step" && msg.author in STEP_OF) { seen.add(msg.author); markUpTo(STEP_OF[msg.author]); }
          if (msg.type === "partial") { try { renderPartial(msg.view, seen); } catch (e) { drawFail(e, "partial"); } }
          if (msg.type === "error") add(msg.retry ? retryBanner(msg.message, text) : banner("danger", msg.message));
          if (msg.type === "done") {
            fallbackText = "";
            work.secs += (Date.now() - t0) / 1000;   // 완료 화면이 이 시간을 쓰므로 그리기 전에 더한다
            work.counted = t0;
            try { render(msg.view, msg.texts || {}, seen); } catch (e) { drawFail(e, "done"); }
            const c = SHOW_AGENTS ? timelineCard(tl, (Date.now() - t0) / 1000) : null;   // 평소엔 숨김, 주소 끝에 ?agents 를 붙이면 보임 (발표용)
            if (c) {   // 눌러야 하는 카드(승인·시간 고르기·Google 확인)가 맨 아래에 남도록 그 위에 넣는다
              const last = log.lastElementChild;
              if (last && last.matches(".card.approve")) log.insertBefore(c, last); else log.appendChild(c);
            }
          }
        }
      }
    } catch (e) {
      if (e && e.message === "rate") add(banner("warn", "지금 사용하는 분이 많아요. 잠시 뒤 다시 시도해 주세요."));
      else add(banner("danger", "연결이 끊겼어요. 잠시 뒤 다시 시도해 주세요."));
    } finally {
      if (work.counted !== t0) work.secs += (Date.now() - t0) / 1000;
      clearInterval(timer); status.remove();
      busy = false; liveDot(false); syncSend();
    }
  }

  // 화면 그리기에서 오류가 나면 '멈춘 것처럼' 보이지 않게 알리고, 원인을 콘솔에 남긴다
  function drawFail(e, where) {
    console.error("[hondi] 화면 그리기 오류", where, e);
    add(banner("danger", `화면을 그리다 문제가 생겼어요 (${where}: ${String((e && e.message) || e).slice(0, 120)}). 새로 고침 후 다시 시도해 주세요.`));
  }
  // ── 결과 그리기 ─────────────────────────────────
  function renderPartial(v, seen) {   // 단계가 끝날 때마다 그 단계의 카드를 먼저 그린다
    if (v.off_topic || !(v.profile && (v.profile.interests || []).length)) return;   // 관심사 없으면 카드 없음
    if (!shown.profile && seen.has("profile") && v.profile && (v.profile.interests || []).length) {
      shown.profile = true; setStep(0, "done"); add(profileCard(v.profile));
    }
    if (v.asking) return;   // 빠진 값을 묻는 중: 기회·매칭 카드 없음
    if (!shown.opp && (seen.has("search_suggestions") || seen.has("matching")) && v.opportunities) {
      shown.opp = true; setStep(1, "done"); add(opportunityCard(v.opportunities, v.search_widgets, v.search_queries));
    }
    if (!shown.match && seen.has("matching") && v.group && v.group.members && v.group.count_including_user != null) {
      shown.match = true; setStep(2, "done"); add(matchCard(v.group));
    }
    if (!shown.schedule && seen.has("schedule") && v.schedule && v.schedule.attempts) {
      shown.schedule = true; add(scheduleCard(v.schedule));
    }
  }

  function render(v, texts, seen) {
    const phase = v.phase;
    const isDiscover = seen.has("profile") || seen.has("matching");   // 역할 전환 때는 매칭만 다시 돈다
    const isCreate = seen.has("schedule") || seen.has("meeting");

    if (isDiscover && v.asking) {   // 지역·시간이 빠짐: 프로필 카드 + 질문 한 번
      setStep(0, "done"); setStep(1, "");
      if (!shown.profile) add(profileCard(v.profile));
      add(el(`<div class="card"><p class="kicker">하나만 더</p><div class="prose">${md(texts.matching || "")}</div></div>`));
      lastPhase = phase; input.focus(); return;
    }
    if (isDiscover && v.off_topic) {   // 관심사가 없는 요청: 검색·매칭 없이 안내만
      resetSteps(); add(el(`<div class="card"><div class="prose">${md(texts.matching || "")}</div></div>`)); lastPhase = phase; return;
    }
    if (isDiscover) {
      setStep(0, "done"); setStep(1, "done"); setStep(2, "done");
      if (!shown.profile) add(profileCard(v.profile));
      if (!shown.opp) add(opportunityCard(v.opportunities, v.search_widgets, v.search_queries));
      if (!shown.match && v.group && v.group.members && v.group.count_including_user != null) add(matchCard(v.group));
      if (phase === "join_open" && v.open_match && v.open_match.id) { setStep(3, "wait"); add(openMeetingCard(v.open_match)); lastPhase = phase; return; }
      if (phase === "awaiting_approval") { setStep(3, "wait"); add(feedbackBar("discover")); add(approvalCard(preferHostNext || v.role === "host_pending", v.group)); preferHostNext = false; }
      else if (v.group && v.group.enough === false) {
        const e = v.waitlist_entry || {};
        if (v.interest_registered && e.id && !myWaits().some((w) => w.id === e.id)) saveWait(e);   // 내 모임 탭에 올림
        add(waitCard(v.group, v.interest_registered, texts.matching)); add(feedbackBar("discover"));
      }
      else if (texts.matching) add(el(`<div class="card"><div class="prose">${md(texts.matching)}</div></div>`));
    }
    if (isCreate) {
      for (let k = 0; k < 4; k++) setStep(k, "done");
      if (seen.has("schedule") && v.schedule && !shown.schedule) add(scheduleCard(v.schedule));   // 시간을 고른 뒤 턴에는 다시 그리지 않음
      if (phase === "choose_slot" && v.schedule && (v.schedule.candidates || []).length) {   // 5번 실패: 가까운 후보 2개 중 고르기
        setStep(4, "wait"); add(slotCard(v.schedule.candidates)); lastPhase = phase; return;
      }
      if (v.schedule && v.schedule.ok === false) {   // 후보도 없음: 캘린더는 건드리지 않음
        setStep(4, ""); setStep(5, "");
        add(banner("warn", "5번 안에 모두가 되는 시간을 찾지 못해 캘린더에는 만들지 않았어요. 내 캘린더의 평일 저녁(특히 수요일)을 비우고 다시 시도하거나, 다른 관심사로 새로 시작해 보세요."));
        lastPhase = phase;
        return;
      }
      if (texts.meeting) lastKit = texts.meeting;   // 흐름에는 그리지 않고 Google 확인 카드·완료 대시보드에서 보여 준다
    }
    if (!isDiscover && !isCreate && phase === "awaiting_approval" && v.role === "host_choice") {   // 열린 모임을 거절: 따로 열기·대기
      if (texts.hondi) add(el(`<div class="card"><div class="prose">${md(texts.hondi)}</div></div>`));
      setStep(3, "wait"); add(approvalCard(false, v.group)); lastPhase = phase; return;
    }
    if (!isDiscover && !isCreate && phase === "awaiting_approval" && v.role === "host_pending") {
      if (texts.hondi) add(el(`<div class="card"><div class="prose">${md(texts.hondi)}</div></div>`));
      setStep(3, "wait"); add(approvalCard(true, v.group)); lastPhase = phase; return;
    }
    const we = v.waitlist_entry || {}, jm = v.joined_meeting || {};
    if (!isDiscover && !isCreate && texts.hondi && v.role === "member" && we.id && !myWaits().some((w) => w.id === we.id)) {
      saveWait(we); add(joinedCard(texts.hondi, !!(v.group && v.group.enough), we.id)); lastPhase = phase; return;
    }
    if (!isDiscover && !isCreate && texts.hondi && v.role === "joined" && jm.id && !myWaits().some((w) => w.id === jm.id)) {
      saveWait({ ...jm, kind: "meeting" }); add(joinedCard(texts.hondi, false, jm.id)); lastPhase = phase; return;
    }
    if (!isDiscover && !isCreate && texts.hondi && !["awaiting_google", "create_failed"].includes(lastPhase) && phase !== "awaiting_google") {
      add(el(`<div class="card"><div class="prose">${md(texts.hondi)}</div></div>`));
    }
    if (phase === "awaiting_google" && v.google) { setStep(5, "wait"); add(googleCard(v.google)); }
    else if (["done", "create_failed"].includes(phase) && (isCreate || lastPhase === "awaiting_google" || lastPhase === "create_failed")) {
      add(resultCard(v.calendar_event, v.schedule, phase, v));
    }
    if (phase === "discover" && isDiscover && v.group && v.group.enough === false) {
      // 사람이 모자라 여기서 끝(대기). 폰에서는 '3/6에서 멈춘 것'처럼 보이므로 이유를 적어 둔다
      stopNote = v.interest_registered ? "사람이 모이면 알려 드려요 · 내 모임에서 확인" : "아직 함께할 사람이 모자라요";
      setStep(3, "");
    }
    lastPhase = phase;
  }

  function profileCard(p) {   // 한 줄 요약: 관심사 │ 지역 │ 시간 │ 반복 │ 수준. '고치기'로 조건을 바로잡고 다시 찾을 수 있다
    const interests = (p.interests || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("");
    const facts = [p.region, (p.availability || []).join(", "), p.recurring, p.level].filter(Boolean)
      .map((x) => `<span class="fact">${esc(x)}</span>`).join("");
    const card = el(`<div class="card slim profile-card"><div class="pc-head"><p class="kicker">${p.edited ? "고친 조건" : "이렇게 이해했어요"}</p>
      <button type="button" class="ghost small pc-edit"><span class="ms" aria-hidden="true">edit</span>고치기</button></div>
      <div class="tags">${interests}${facts}</div><div class="pc-form" hidden></div></div>`);
    card.querySelector(".pc-edit").addEventListener("click", () => {
      if (busy) { toast("지금 찾는 중이에요. 끝난 뒤에 고칠 수 있어요."); return; }
      const f = card.querySelector(".pc-form");
      if (!f.hidden) { f.hidden = true; return; }
      f.innerHTML = ""; f.appendChild(profileForm(p, card)); f.hidden = false;
    });
    return card;
  }
  // 조건 고치기: 관심사(✕로 빼기·추가), 지역, 시간, 매주. 고친 그대로 서버에 넘기고 모델은 조건을 다시 뽑지 않는다
  function profileForm(p, card) {
    let ints = [...(p.interests || [])];
    const times = [...new Set([...PRESET_TIMES, ...(p.availability || [])])];
    const form = el(`<div class="pc-in">
      <div class="pc-row"><span class="pc-label">관심사</span><div class="pc-ints"></div>
        <span class="set-add"><input type="text" class="pc-new" maxlength="20" placeholder="관심사 추가" aria-label="관심사 추가"><button type="button" class="btn-secondary small pc-add">추가</button></span></div>
      <div class="pc-row"><span class="pc-label">지역</span><input type="text" class="pc-region" maxlength="20" value="${esc(p.region || "")}" placeholder="예: 제주시, 서울 마포구" aria-label="지역"></div>
      <div class="pc-row"><span class="pc-label">시간</span><div class="set-chips pc-times">${times.map((t) =>
        `<button type="button" class="chip${(p.availability || []).includes(t) ? " on" : ""}" role="checkbox" aria-checked="${(p.availability || []).includes(t)}" data-v="${esc(t)}">${esc(t)}</button>`).join("")}</div></div>
      <label class="pc-row pc-check"><input type="checkbox" class="pc-weekly" ${p.recurring ? "checked" : ""}> 매주 이어 가는 모임</label>
      <p class="err" hidden></p>
      <div class="btn-row"><button type="button" class="btn-primary pc-go"><span class="ms" aria-hidden="true">refresh</span>이 조건으로 다시 찾기</button>
        <button type="button" class="ghost pc-cancel">취소</button></div>
      <p class="muted small">검색과 사람 모으기를 다시 해요. 고친 그대로 쓰고, AI가 조건을 다시 해석하지 않아요.</p></div>`);
    const drawInts = () => {
      const box = form.querySelector(".pc-ints");
      box.innerHTML = ints.map((t, i) => `<span class="chip on pc-int">${esc(t)}<button type="button" class="pc-x" data-i="${i}" aria-label="${esc(t)} 빼기"><span class="ms" aria-hidden="true">close</span></button></span>`).join("")
        || '<span class="muted">관심사를 하나 이상 넣어 주세요</span>';
      box.querySelectorAll(".pc-x").forEach((b) => b.addEventListener("click", () => { ints.splice(+b.dataset.i, 1); drawInts(); }));
    };
    drawInts();
    const add1 = () => {
      const i = form.querySelector(".pc-new"), v = i.value.trim().replace(/[<>"]/g, "").slice(0, 20);
      if (v && !ints.includes(v) && ints.length < 5) { ints.push(v); drawInts(); }
      i.value = "";
    };
    form.querySelector(".pc-add").addEventListener("click", add1);
    form.querySelector(".pc-new").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); add1(); } });
    form.querySelectorAll(".pc-times .chip").forEach((c) => c.addEventListener("click", () => {
      const on = !c.classList.contains("on"); c.classList.toggle("on", on); c.setAttribute("aria-checked", String(on));
    }));
    form.querySelector(".pc-cancel").addEventListener("click", () => { card.querySelector(".pc-form").hidden = true; });
    form.querySelector(".pc-go").addEventListener("click", () => {
      const err = form.querySelector(".err");
      if (!ints.length) { err.textContent = "관심사를 하나 이상 넣어 주세요."; err.hidden = false; return; }
      if (busy) return;
      const prof = { interests: ints, region: form.querySelector(".pc-region").value.trim(),
        availability: [...form.querySelectorAll(".pc-times .chip.on")].map((c) => c.dataset.v).slice(0, 3),
        recurring: form.querySelector(".pc-weekly").checked ? (p.recurring || "매주") : "", level: p.level || "" };
      card.querySelector(".pc-form").hidden = true;
      const summary = [prof.interests.join(", "), prof.region, prof.availability.join(", ")].filter(Boolean).join(" · ");
      resetSteps(); markUpTo(0);
      send(`조건을 고쳐서 다시 찾아 주세요: ${summary}`, { profile: prof });
    });
    return form;
  }

  function oppLine(it) {
    const u = safeUrl(it.source_url);
    return `<div class="opp-line"><span class="badge">${esc(it.kind)}</span>${it.is_regular && it.kind === "모임" ? '<span class="badge">정기</span>' : ""}
      <span class="t">${esc(it.title)}</span>${u ? `<a class="src" href="${esc(u)}" target="_blank" rel="noopener">${esc(it.source_title || "출처")}</a>` : ""}</div>`;
  }
  function opportunityCard(o, widgets, queries) {
    work.searches = Math.max(work.searches, (queries || []).length);
    // 모임·행사를 먼저, 장소는 뒤로 보내고 3개만 보여 준다 (장소는 마지막 대시보드에서 따로 안내)
    const all = (o.items || []).slice().sort((a, b) => (a.kind === "장소") - (b.kind === "장소"));
    const top = all.slice(0, 3).map(oppLine).join("");
    const none = !(o.regular_meetup_count > 0);
    const card = el(`<div class="card"><p class="kicker">찾아본 결과</p>
      <h3 class="headline">${esc(o.judgement || "")} <span class="next${none ? "" : " found"}">${none ? "→ 그래서 새로 만들게요"
        : '<span class="nx-badge"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 1.5l2.2 5.6 5.8.4-4.5 3.7 1.5 5.8L10 13.8 5 17l1.5-5.8L2 7.5l5.8-.4z"/></svg>혼디가 찾아냈어요</span><span class="nx-text"><mark>이 모임에 가 봐도 좋고</mark>, 혼디가 함께할 사람을 <mark>따로 모아 볼게요</mark></span>'}</span></h3>
      ${top || '<p class="muted">출처가 확인된 결과가 없어요.</p>'}
      <div class="gs"></div></div>`);
    const gs = card.querySelector(".gs");
    if (widgets && widgets.length) {
      // 카드 맨 아래에 작게 모아 둔다. 위젯 내용은 Google이 보낸 그대로 (규칙: 검색 추천은 그대로 보여 줘야 함)
      gs.classList.add("on");
      gs.appendChild(el('<p class="gs-label">Google 검색 추천 <span class="muted">· 혼디가 찾을 때 쓴 검색어</span></p>'));
      widgets.forEach((html) => {   // Google 검색 추천 위젯: 받은 그대로, 격리된 틀 안에 표시
        const f = document.createElement("iframe");
        f.className = "widget"; f.title = "Google 검색 추천";
        // 스크립트는 막은 채(allow-scripts 없음) 높이만 재려고 같은 출처를 허용한다
        f.setAttribute("sandbox", "allow-popups allow-popups-to-escape-sandbox allow-same-origin");
        f.addEventListener("load", () => {
          try { const h = f.contentDocument.documentElement.scrollHeight; if (h) f.style.height = Math.min(h, 240) + "px"; } catch { /* 그대로 둔다 */ }
        });
        // 틀 자체의 기본 여백만 없앤다 (위젯 내용은 손대지 않음)
        f.srcdoc = `<base target="_blank"><style>html,body{margin:0;padding:0;background:transparent}</style>${html}`;
        gs.appendChild(f);
      });
    } else if (queries && queries.length) {
      gs.innerHTML = `<p class="muted">Google 검색 추천: ${queries.map((q) => `<a href="https://www.google.com/search?q=${encodeURIComponent(q)}" target="_blank" rel="noopener">${esc(q)}</a>`).join(" · ")}</p>`;
    }
    return card;
  }

  function matchCard(g) {
    const members = (g.members || []).map((m) => `<div class="member"><b>${esc(m.display_name)}</b>
      <span class="badge${m.mode === "온라인" ? " online" : ""}">${esc(m.mode)}</span><span class="muted">${esc((m.matched_interests || []).join(", "))} · ${esc(m.region)}</span></div>`).join("");
    const dec = (g.decisions || []);
    // 판단 기록은 접어 두고, 사람이 읽는 말 한 줄만 먼저 보여 준다 ('조건 완화 n단계' 같은 내부 용어는 쓰지 않음)
    const lines = dec.map((d) => `<p class="log-line">${esc(d.observed)} → ${esc(d.action)}</p>`).join("");
    const wider = g.level > 0 && g.enough ? '<p class="muted">사람이 모자라 비슷한 관심사·가까운 지역까지 넓혀서 찾았어요.</p>' : "";
    const outside = !g.enough && dec[0] && dec[0].reason === "시범 지역 밖"
      ? `<p class="muted">${esc(dec[0].observed)}. 관심 등록을 해 두면 이 지역에서 비슷한 사람이 생길 때 알려 드려요.</p>` : "";
    const head = g.enough
      ? `<span class="count">${esc(g.count_including_user)}명</span> <span class="muted">이 함께할 수 있어요 (나 포함${g.max_size ? ` · 최대 ${esc(g.max_size)}명` : ""})</span>${g.waiting_more ? `<p class="muted">희망자가 더 있어 잘 맞는 순서로 골랐어요. ${esc(g.waiting_more)}명은 다음 모임에 먼저 초대해요.</p>` : ""}`
      : `<span class="count">${esc(g.count_including_user)}명</span> <span class="muted">뿐이에요 · 모임은 ${esc(g.min_size || 3)}명부터 만들어요</span>`;
    return el(`<div class="card"><p class="kicker">함께할 사람</p>
      <p class="headline">${head}</p>
      ${wider}${outside}
      ${members ? `<details class="more"><summary>참가자 ${esc((g.members || []).length)}명 보기</summary>${members}</details>` : ""}
      ${lines ? `<details class="more"><summary>어떻게 찾았는지 보기</summary>${lines}</details>` : ""}</div>`);
  }

  function sizeChips(g) {   // 최소 인원(혼디 규칙)~활동별 최대 안에서만 고를 수 있다
    const lo = Math.max(+(g && g.min_size) || 3, +(g && g.count_including_user) || 1), hi = Math.max(lo, +(g && g.max_size) || 6);
    let out = "";
    for (let n = lo; n <= hi; n++) out += `<button type="button" class="size${n === lo ? " on" : ""}" data-n="${n}">${n}명</button>`;
    return out;
  }

  function openMeetingCard(m) {   // 같은 조건으로 이미 열린 모임: 모임장 선택지 없이 참여 신청만
    const card = el(`<div class="card approve" role="dialog" aria-label="열린 모임 참여"><p class="kicker">이미 열린 모임이 있어요</p>
      <h3>${esc(m.title || "모임")}</h3>
      <div class="tags"><span class="fact">매주 ${esc(m.weekday)} ${esc(m.time)}${m.end ? "–" + esc(m.end) : ""}</span><span class="fact">${esc(m.place || "장소 확정 전")}</span>
        <span class="fact">지금 ${esc(m.count)}명 · 남은 자리 ${esc(m.seats_left)}명</span></div>
      <p class="muted">같은 조건의 모임이 이미 있어서 새로 만들지 않고 먼저 보여 드려요. 신청하면 모임을 연 분이 수락해야 확정돼요 (24시간 안에 답이 없으면 신청이 풀려요). 시간이 안 맞으면 따로 열 수도 있어요.</p>
      <div class="btn-row"><button type="button" class="approve-btn join">이 모임에 참여 신청</button><button type="button" class="ghost cancel">신청 안 할래요 (따로 열기·대기)</button></div></div>`);
    card.querySelector(".join").addEventListener("click", () => { card.querySelectorAll("button").forEach((b) => (b.disabled = true)); send("참여 신청"); });
    card.querySelector(".cancel").addEventListener("click", () => { card.querySelectorAll("button").forEach((b) => (b.disabled = true)); send("취소"); });
    return card;
  }

  function approvalCard(preferHost, g) {
    // 역할 카드를 눌러 고르고(선택 표시만), 아래 [선택] 버튼을 눌러야 실제로 진행한다
    const card = el(`<div class="card approve" role="dialog" aria-label="역할 고르기"><p class="kicker">어떻게 할까요?</p>
      <h3>이 분들과 함께할 수 있어요. 역할을 골라 주세요</h3>
      <p class="nudge"><span class="ms" aria-hidden="true">campaign</span>지금 열면 <b>바로 모임이 시작돼요.</b> 진행은 회차마다 혼디가 랜덤으로 돌아가며 정하고, 어려운 일(시간 맞추기·진행안)도 혼디가 해요.</p>
      <div class="roles" role="radiogroup" aria-label="역할">
        <button type="button" class="role" role="radio" aria-checked="false" data-v="host"><span class="rec">추천</span><span class="ms" aria-hidden="true">flag</span><b>모임 열기</b>
          <span>내 캘린더에 매주 4회 일정을 만들고 Meet 링크를 붙여요. 시간·장소 변경은 내가, 진행은 모두가 돌아가며 해요.</span></button>
        <button type="button" class="role" role="radio" aria-checked="false" data-v="member"><span class="ms" aria-hidden="true">hourglass_top</span><b>대기할래요</b>
          <span>지금은 열지 않고 대기 목록에 올려요. 누가 같은 모임을 열면 초대받아요.</span></button>
      </div>
      <div class="size-pick" hidden><p class="kicker">원하는 인원 (나 포함)</p><div class="size-row">${sizeChips(g)}</div>
        <p class="muted size-note"></p></div>
      <p class="muted">초대 메일은 보내지 않고, 참석자끼리 서로의 이메일은 보이지 않아요.</p>
      <p class="err" hidden></p>
      <div class="btn-row"><button type="button" class="approve-btn confirm" disabled>선택</button><button type="button" class="ghost cancel">취소</button></div></div>`);
    const roles = card.querySelectorAll(".role"), confirm = card.querySelector(".confirm"), cancel = card.querySelector(".cancel");
    let pick = "";
    const now = Math.max(1, +(g && g.count_including_user) || 1);
    let size = now;
    const box = card.querySelector(".size-pick"), note = card.querySelector(".size-note");
    const sayNote = () => { const more = size - now;
      note.textContent = more > 0 ? `지금 ${now}명으로 바로 시작하고, ${more}자리는 계속 모집해요. 같은 조건으로 오는 분이 참여 신청할 수 있어요.` : `지금 모인 ${now}명으로 시작해요.`; };
    card.querySelectorAll(".size").forEach((b) => b.addEventListener("click", () => {
      size = +b.dataset.n; card.querySelectorAll(".size").forEach((x) => x.classList.toggle("on", x === b)); sayNote();
    }));
    sayNote();
    roles.forEach((r) => r.addEventListener("click", () => {
      pick = r.dataset.v; box.hidden = pick !== "host";
      roles.forEach((x) => { const on = x === r; x.classList.toggle("on", on); x.setAttribute("aria-checked", String(on)); });
      confirm.disabled = false;
      confirm.textContent = pick === "host" ? "선택 · 모임 열기" : "선택 · 대기하기";
      card.querySelector(".err").hidden = true;
    }));
    confirm.addEventListener("click", () => {
      if (!pick) return;
      if (pick === "member") { card.querySelectorAll("button").forEach((b) => (b.disabled = true)); send("참여만 할래요"); return; }
      card.querySelectorAll("button").forEach((b) => (b.disabled = true));
      setStep(3, "done"); send(size > now ? `진행 ${size}명` : "진행");
    });
    cancel.addEventListener("click", () => { card.querySelectorAll("button").forEach((b) => (b.disabled = true)); send("취소"); });
    if (preferHost) roles[0].click();   // 역할을 바꾸러 온 경우: 모임장을 미리 골라 둔다
    setTimeout(() => (preferHost ? confirm : roles[0]).focus(), 300);
    return card;
  }


  const DAYS = ["일", "월", "화", "수", "목", "금", "토"];
  function shortWindow(w) {   // "2026-12-09T18:00:00|2026-12-09T22:00:00" → "12-09 (수) 18:00~22:00"
    const [a, b] = String(w || "").split("|");
    const d = new Date((a || "").slice(0, 19));
    if (!a || !b || isNaN(d)) return String(w || "");
    return `${a.slice(5, 10)} (${DAYS[d.getDay()]}) ${a.slice(11, 16)}~${b.slice(11, 16)}`;
  }

  function scheduleCard(s) {
    const tries = (s.attempts || []).filter((a) => a.try !== "선택");
    const log = (s.attempts || []).map((a) => `<p class="log-line${/확정|고름/.test(a.result) ? " last" : ""}">${a.try === "선택" ? "선택" : `시도 ${esc(a.try)}/${esc(s.max_tries || 5)}`} · ${esc(shortWindow(a.window))} · ${esc(a.result)}</p>`).join("");
    const when = s.ok && s.start ? `${s.start.slice(5, 10)} (${esc(s.weekday)}) ${s.start.slice(11, 16)}` : "";
    const head = s.ok ? `${tries.length}번 시도 → <b>${when}</b> ${s.chosen_by_user ? "직접 고른 시간" : "확정"}`
      : `${tries.length}번 시도했지만 모두가 되는 시간이 없었어요`;
    return el(`<div class="card slim"><p class="kicker">일정 맞추기</p><p class="headline">${head}</p>
      ${log ? `<details class="more"><summary>시도 기록 보기</summary>${log}</details>` : ""}</div>`);
  }

  function slotCard(cands) {
    const btns = cands.map((c, i) => `<button type="button" class="choice" data-i="${i + 1}">${esc(c.label)}</button>`).join("");
    const card = el(`<div class="card approve" role="dialog" aria-label="시간 고르기"><p class="kicker">시간 고르기</p>
      <h3>5번 안에 모두가 되는 시간을 찾지 못했어요</h3>
      <p class="muted">혼디가 안 되는 분이 가장 적은 후보 2개를 골랐어요. 안 되는 분은 온라인 참여나 다음 회차로 안내해요.</p>
      <p class="err" hidden></p>
      <div class="btn-row slot-row">${btns}<button type="button" class="ghost">취소</button></div></div>`);
    card.querySelectorAll(".choice").forEach((b) => b.addEventListener("click", () => {
      card.querySelectorAll("button").forEach((x) => (x.disabled = true));
      add(el(`<div class="bubble-user">${esc(b.textContent)}</div>`));
      send(b.dataset.i, { echo: false });
    }));
    card.querySelector(".ghost").addEventListener("click", () => { card.querySelectorAll("button").forEach((x) => (x.disabled = true)); send("취소"); });
    return card;
  }

  // 진행안·모집글을 나눈다 (모델 글 → {plan, recruit}). 예전 '오픈채팅 모집글' 제목도 받는다
  function splitKit(text) {
    const t = String(text || "");
    const parts = t.split(/\*\*(?:오픈채팅 |모임 )?모집글\*\*/);
    const clean = (x) => (x || "").replace(/\*\*첫 모임은 이렇게 해요[^*]*\*\*/, "").replace(/\*\*/g, "")
      .split("\n").map((l) => l.trim()).filter((l) => l && !/2주 뒤/.test(l)).join("\n");
    return { plan: clean(parts[0]), recruit: clean(parts[1]) };
  }
  // 초안을 보여 주고 바로 고쳐 쓸 수 있게 한다 (고친 내용은 이 화면에서 복사·공유에 쓴다)
  let kitEdit = { plan: "", recruit: "" };
  function kitCard(text) {
    lastKit = text;
    kitEdit = splitKit(text);
    const rows = (x) => Math.min(8, Math.max(3, x.split("\n").length + 1));
    const card = el(`<div class="card kit"><div class="card-head"><div><h3>첫 모임 진행안 · 모집글</h3>
      <p class="muted">주제에 맞춘 초안이에요. 눌러서 바로 고쳐 쓸 수 있어요.</p></div><span class="badge">초안</span></div>
      <label class="kit-label" for="kit-plan"><span class="ms" aria-hidden="true">edit_note</span>첫 모임은 이렇게 해요</label>
      <textarea id="kit-plan" class="kit-edit" rows="${rows(kitEdit.plan)}">${esc(kitEdit.plan)}</textarea>
      <label class="kit-label" for="kit-recruit"><span class="ms" aria-hidden="true">campaign</span>모임 모집글</label>
      <textarea id="kit-recruit" class="kit-edit" rows="${rows(kitEdit.recruit)}">${esc(kitEdit.recruit)}</textarea>
      <div class="btn-row"><button type="button" class="copy" data-k="recruit"><span class="ms" aria-hidden="true">content_copy</span><span class="t">모집글 복사</span></button>
      <button type="button" class="copy ghost" data-k="plan"><span class="ms" aria-hidden="true">content_copy</span><span class="t">진행안 복사</span></button>
      <button type="button" class="ghost reset"><span class="ms" aria-hidden="true">undo</span><span class="t">초안으로 되돌리기</span></button></div></div>`);
    const plan = card.querySelector("#kit-plan"), rec = card.querySelector("#kit-recruit");
    plan.addEventListener("input", () => { kitEdit.plan = plan.value; });
    rec.addEventListener("input", () => { kitEdit.recruit = rec.value; });
    card.querySelectorAll(".copy").forEach((btn) => btn.addEventListener("click", async () => {
      const t = btn.querySelector(".t"), label = t.textContent;
      const body = (kitEdit[btn.dataset.k] || "") + (btn.dataset.k === "recruit" && chatLink ? `\n오픈채팅: ${chatLink}` : "")
        + (btn.dataset.k === "recruit" && joinLink ? `\n참여 신청: ${joinLink}` : "");
      try { await navigator.clipboard.writeText(body); t.textContent = "복사했어요"; } catch { t.textContent = "복사하지 못했어요"; }
      setTimeout(() => { t.textContent = label; }, 1500);
    }));
    card.querySelector(".reset").addEventListener("click", () => {
      kitEdit = splitKit(lastKit); plan.value = kitEdit.plan; rec.value = kitEdit.recruit;
    });
    return card;
  }

  function googleCard(g) {
    const choices = (g.choices || []).map((c, i) => `<button type="button" class="choice" data-i="${i + 1}">${esc(c.label)}</button>`).join("");
    const card = el(`<div class="card approve" role="dialog" aria-label="Google 캘린더 확인"><p class="kicker">Google 캘린더 확인 요청</p>
      <h3>${esc(g.question)}</h3><div class="prose">${md(g.message)}</div>
      ${lastKit ? `<details class="more"><summary>첫 모임 진행안·모집글 미리보기</summary><div class="prose">${md(lastKit)}</div></details>` : ""}
      <p class="err" hidden></p>
      <div class="btn-row">${choices}</div><p class="muted">Google이 보낸 선택지를 그대로 보여 드려요. 혼디가 대신 고르지 않아요.</p></div>`);
    card.querySelectorAll(".choice").forEach((b) => b.addEventListener("click", () => {
      card.querySelectorAll("button").forEach((x) => (x.disabled = true));
      send(b.dataset.i, { echo: false });
      add(el(`<div class="bubble-user">${esc(b.textContent)}</div>`));
    }));
    return card;
  }

  function resultCard(ev, s, phase, v) {
    if (ev && ev.ok) {
      for (let k = 0; k < 6; k++) setStep(k, "done");
      return dashboard(ev, s, v || {});
    }
    if (ev && ev.denied) { setStep(5, ""); return banner("warn", "허용하지 않으셔서 캘린더에는 만들지 않았어요."); }
    const card = el(`<div class="card fail"><p class="kicker" style="color:var(--danger)">캘린더 등록 실패</p>
      <p>캘린더에는 아무것도 만들어지지 않았어요.</p><p class="muted">${esc((ev && ev.error) || "결과가 없어요.")}</p>
      ${phase === "create_failed" ? '<div class="btn-row"><button type="button" class="ghost">다시 시도</button></div>' : ""}</div>`);
    const retry = card.querySelector("button");
    if (retry) retry.addEventListener("click", () => { retry.disabled = true; send("다시"); });
    return card;
  }

  // ── 완료 대시보드 ───────────────────────────────
  function addDays(iso, n) { const d = new Date(iso.slice(0, 19)); d.setDate(d.getDate() + n); return d; }
  const mmdd = (d) => `${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getDate()).padStart(2, "0")}`;

  // ── 진행자 룰렛: 회차마다 돌아가며 진행 (순서는 서버 코드가 랜덤으로 정함, 화면은 보여 주기만) ──
  let rouletteShown = false;
  const shownSummary = new Set();   // 요약 창을 이미 띄운 모임
  function rotationLine(rot) {
    if (!rot || !rot.length) return "";
    return `<p class="host"><span class="ms" aria-hidden="true">casino</span><b>진행 순서</b> · ${rot.map((n, i) => `${i + 1}회 ${esc(n)}`).join(" → ")}
      <button type="button" class="ghost small see-roulette">진행자 뽑기 보기</button></p>`;
  }
  function showRoulette(rot) {
    const names = [...new Set(rot)];
    const n = names.length, seg = 360 / n;
    // 조각 색: 테마가 --rl-colors 로 정하면 그 색, 없으면 원래 초록 계열 (예전 디자인 그대로)
    const themed = (getComputedStyle(document.documentElement).getPropertyValue("--rl-colors") || "").split(",").map((c) => c.trim()).filter(Boolean);
    const colors = themed.length ? themed : ["#005130", "#246A46", "#3d8a5f", "#7fbf95", "#b07d00", "#d9a400", "#5a6f62", "#8aa596"];
    const grad = names.map((_, i) => `${colors[i % colors.length]} ${i * seg}deg ${(i + 1) * seg}deg`).join(", ");
    const labels = names.map((nm, i) => `<span class="rl-name" style="transform: rotate(${i * seg + seg / 2}deg) translateY(-92px) rotate(-${i * seg + seg / 2}deg)">${esc(nm)}</span>`).join("");
    const win = names.indexOf(rot[0]);
    const turn = 360 * 5 + (360 - (win * seg + seg / 2));   // 1회 진행자가 맨 위 화살표에 오도록
    const ov = el(`<div class="roulette" role="dialog" aria-modal="true" aria-label="진행자 룰렛">
      <div class="rl-box"><p class="kicker">첫 모임 진행자 뽑기</p>
        <div class="rl-wrap"><div class="rl-pin" aria-hidden="true">▼</div><div class="rl-wheel" style="background: conic-gradient(${grad})">${labels}</div></div>
        <div class="rl-result" hidden><h3>1회차 진행자: <b>${esc(rot[0])}</b>!</h3>
          <ol class="rl-order">${rot.map((nm, i) => `<li>${i + 1}회 · ${esc(nm)}</li>`).join("")}</ol>
          <div class="rl-guide"><p class="kicker">진행자가 할 일</p><ul>
            <li>시작 5분 전 도착해서 자리 잡기</li><li>인사하고 오늘 할 것 소개 (혼디 진행안 그대로 써도 돼요)</li>
            <li>시간 지키기, 끝날 때 다음 회차 진행자 알려 주기</li></ul></div>
          <p class="muted">진행은 모두가 한 번씩 돌아가며 해요. 시간·장소 변경은 일정 관리자가 해요.</p></div>
        <div class="btn-row"><button type="button" class="btn-primary rl-close" disabled>확인</button></div></div></div>`);
    document.body.appendChild(ov);
    const wheel = ov.querySelector(".rl-wheel"), close = ov.querySelector(".rl-close");
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    requestAnimationFrame(() => { wheel.style.transform = `rotate(${turn}deg)`; });
    setTimeout(() => { ov.querySelector(".rl-result").hidden = false; close.disabled = false; close.focus(); }, reduce ? 50 : 3300);
    close.addEventListener("click", () => ov.remove());
    ov.addEventListener("click", (e) => { if (e.target === ov && !close.disabled) ov.remove(); });
  }

  let rotNow = [];
  function weeksStrip(s, ev) {   // 매주 4회 반복 일정 (RRULE COUNT=4), 3회차 = 첫 모임 2주 뒤 후속 확인
    if (!s || !s.start) return "";
    const labels = ["1회차 · 첫 모임", "2회차", "3회차 · 후속 확인", "4회차"];
    const cls = ["first", "", "follow", ""];
    const cells = [0, 1, 2, 3].map((i) => { const d = addDays(s.start, 7 * i);
      const who = (rotNow[i] ? ` · 진행 ${esc(rotNow[i])}` : "");
      return `<div class="wk ${cls[i]}"><span class="d">${mmdd(d)} (${DAYS[d.getDay()]})</span><span class="l">${labels[i]}${who}</span></div>`; }).join("");
    return `<div class="weeks"><div class="weeks-head"><span>Google 캘린더 반복 일정 · ${ev.no_guests ? `함께하는 사람 ${esc(ev.attendees)}명` : `${esc(ev.attendees)}명 초대 (초대 메일 발송 없음)`}</span>
      <span>${s.chosen_by_user ? "직접 고른 시간" : "내 일정 겹침 없음"}</span></div><div class="weeks-row">${cells}</div></div>`;
  }

  function venueCard(ev, v) {   // 장소: 찾은 기회(kind=장소) 중 일정 장소와 같은 것의 주소·출처 + Google 지도 링크 (키 없음)
    const loc = String(ev.location || "");
    const pending = !loc || /확정 전/.test(loc);
    const items = ((v.opportunities || {}).items || []).filter((it) => it.kind === "장소");
    const norm = (x) => String(x || "").replace(/\s+/g, "");
    const hit = items.find((it) => norm(loc).includes(norm(it.title)) || norm(it.title).includes(norm(loc)));
    const src = hit && safeUrl(hit.source_url);
    const area = v.meet_area || {};
    // 장소가 정해졌으면 그 장소, 아니면 '가운데 동네 + 장소 종류'로 지도에 핀 (API 키 없는 퍼가기 주소)
    const kw = (loc.match(/근처\s+([^·\s(]+)/) || [])[1] || "카페";
    const reg = String((v.profile || {}).region || "");
    let query = pending ? `${area.name || ""} ${kw}`.trim() : `${loc} ${(hit && hit.place) || area.name || ""}`.trim();
    if (query && reg && !query.includes(reg.replace(/시$/, ""))) query = `${reg} ${query}`;   // 다른 지역의 같은 이름 장소로 가지 않게
    const q = encodeURIComponent(query);
    const map = query ? `https://www.google.com/maps/search/?api=1&query=${q}` : "";
    // 지도 가운데를 따로 정하지 않는다(ll 없음): 정하면 가운데 동네가 중앙이 되고 핀은 한쪽으로 밀림 → 핀이 화면 가운데에 오게
    // 대신 검색어에 동네 이름을 넣어 다른 지역의 같은 이름 장소로 가지 않게 한다
    const embed = query ? `https://maps.google.com/maps?q=${q}&z=15&output=embed` : "";
    const who = (area.from || []).filter((n) => n !== "나");
    return `<article class="card"><div class="card-head"><div><h3>모임 장소</h3><p class="muted">누구나 드나드는 공개된 곳에서 모여요 · 캘린더 일정에 위치 첨부</p></div>
      <span class="badge demo">공개 장소</span></div>
      <div class="venue-addr"><span class="ms" aria-hidden="true">location_on</span><div><b>${esc(pending ? "장소 확정 전" : loc)}</b>
      ${hit && hit.place ? `<p class="muted">${esc(hit.place)}</p>` : ""}${hit && hit.summary ? `<p class="muted">${esc(hit.summary)}</p>` : ""}
      ${area.name ? `<p class="muted">모이기 좋은 곳: <b>${esc(area.name)} 근처</b> · 나${who.length ? "와 " + esc(who.join("·")) : ""}의 가운데 (온라인 참여자 제외)</p>` : ""}</div></div>
      ${embed ? `<div class="map-wrap"><iframe class="map" title="모임 장소 지도" src="${esc(embed)}" loading="lazy" referrerpolicy="no-referrer-when-downgrade"></iframe></div>` : ""}
      <div class="card-foot"><span>${src ? `<a class="src" href="${esc(src)}" target="_blank" rel="noopener">출처: ${esc(hit.source_title || "링크")}</a>` : '<span class="muted">출처: 검색 결과에 없음</span>'}</span>
      ${map ? `<a class="btn-secondary" href="${esc(map)}" target="_blank" rel="noopener"><span class="ms" aria-hidden="true">map</span>${pending ? "근처 장소 찾아보기" : "Google 지도에서 보기"}</a>` : ""}</div></article>`;
  }

  function pointCalendar(ev, s) {   // 머리말 바로 가기를 첫 모임이 있는 주로, 일정을 만든 계정으로 열게 한다
    if (!s || !s.start) return;
    const auth = "";
    const [y, m, d] = s.start.slice(0, 10).split("-");
    $("#cal-badge").href = `https://calendar.google.com/calendar/r/week/${y}/${+m}/${+d}${auth ? "?authuser=" + encodeURIComponent(auth) : ""}`;
  }

  // ── 혼디가 대신한 일 (숫자) + 혼자 했다면 vs 혼디 ──
  // 숫자는 이 화면에서 실제로 센 값만 쓴다: 검색어 수, 일한 에이전트 수(이름 기준), 혼디가 처리한 시간, 내가 보낸 횟수
  function workCard(people) {
    const names = new Set([...work.agents].filter((a) => a in AGENTS).map((a) => AGENTS[a].name));
    const secs = Math.round(work.secs);
    const tiles = [
      work.searches ? { ic: "travel_explore", n: work.searches, u: "번", k: "Google 검색" } : null,
      names.size ? { ic: "hub", n: names.size, u: "개", k: "에이전트가 함께 일함" } : null,
      people ? { ic: "group", n: people, u: "명", k: "사람 모음" } : null,
      { ic: "event_repeat", n: 4, u: "회", k: "캘린더에 등록" },
      secs ? { ic: "timer", n: secs, u: "초", k: "혼디가 일한 시간" } : null,
    ].filter(Boolean);
    const asks = Math.max(0, work.turns - 1);
    const chores = ["모임·장소 검색", "사람 모으기", "모두 되는 시간 맞추기", "캘린더에 일정 공유"];
    const tick = '<svg viewBox="0 0 20 20" aria-hidden="true"><path pathLength="1" d="M5 10.5l3.2 3.2L15 7"/></svg>';
    return `<section class="dash-work" aria-label="혼디가 대신한 일">
      <div class="dw-aura" aria-hidden="true"><i></i><i></i><i></i></div>
      <div class="dw-head"><p class="dw-eyebrow">혼디가 대신한 일</p>
        <h3 class="dw-title">한 문장으로,<br><span>여기까지 끝냈어요</span></h3></div>
      <div class="dw-tiles" style="--n:${tiles.length}">${tiles.map((t, i) => `<div class="dw-tile" style="--i:${i}">
        <span class="dw-n"><b data-to="${t.n}">${t.n}</b><small>${t.u}</small></span><span class="dw-k">${t.k}</span></div>`).join("")}</div>
      <div class="dw-vs">
        <div class="dw-col alone"><p class="dw-h">혼자 했다면</p>
          <ul>${chores.map((c, i) => `<li style="--i:${i}"><span class="no">${i + 1}</span><span class="t">${c}</span></li>`).join("")}</ul>
          <p class="dw-foot">단톡방에서 여러 번 오가며 하나씩</p></div>
        <div class="dw-arrow" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M5 12h13M13 6l6 6-6 6"/></svg></div>
        <div class="dw-col hondi"><p class="dw-h">혼디와 함께</p>
          <ul>${chores.map((c, i) => `<li style="--i:${i}"><span class="ok">${tick}</span><span class="t">${c}</span></li>`).join("")}</ul>
          <p class="dw-foot">에이전트가 한 번에 끝냈어요</p></div>
      </div></section>`;
  }
  // '혼디가 대신한 일' 움직임(숫자 올라가기·줄 긋기·체크)은 카드가 실제로 보일 때 시작한다 (요약 창 뒤에서 끝나 버리지 않게)
  function playWork(root) {
    const w = root.querySelector(".dash-work"); if (!w || w.classList.contains("play")) return;
    w.classList.add("play"); countUp(w);
  }
  // 요약 창을 닫은 뒤: 완료 화면을 맨 위에 → 잠깐 멈춤 → 천천히 내려가며 '혼디가 대신한 일'까지 다 보이게
  function panToWork(dash) {
    const head = document.querySelector("header"), comp = document.querySelector("#composer .composer-in") || document.querySelector("#composer");
    const topGap = (head ? head.getBoundingClientRect().bottom : 0) + 12;
    const botGap = (comp ? innerHeight - comp.getBoundingClientRect().top : 90) + 28;
    const glide = (to, ms) => new Promise((res) => {
      const from = scrollY, d = to - from, t0 = performance.now();
      if (Math.abs(d) < 2 || matchMedia("(prefers-reduced-motion: reduce)").matches) { scrollTo(0, to); return res(); }
      const step = (now) => {
        const k = Math.min(1, (now - t0) / ms), e = k < .5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
        scrollTo(0, from + d * e); if (k < 1) requestAnimationFrame(step); else res();
      };
      requestAnimationFrame(step);
    });
    const shown = (e) => e && e.getClientRects().length ? e : null;   // 예전 디자인(?theme=classic)에서는 두 카드가 숨겨져 있다
    const hero = shown(dash.querySelector(".dash-hero")) || dash, work = shown(dash.querySelector(".dash-work"));
    const heroTop = scrollY + hero.getBoundingClientRect().top - topGap;
    glide(heroTop, 450).then(() => new Promise((r) => setTimeout(r, 450))).then(() => {
      if (!work) return;
      const r = work.getBoundingClientRect();
      // 카드 아래 끝이 입력창 위에 오게. 화면이 커서 둘 다 보이면 움직이지 않는다
      const want = scrollY + r.bottom - (innerHeight - botGap);
      const to = Math.max(heroTop, Math.min(want, scrollY + r.top - topGap));
      setTimeout(() => playWork(dash), to > scrollY + 2 ? 350 : 0);
      return glide(to, 1000);
    });
  }
  function countUp(root) {   // 숫자가 0부터 올라간다 (움직임 줄이기 설정이면 바로 최종 값)
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    root.querySelectorAll(".dw-n b[data-to]").forEach((b, i) => {
      const to = +b.dataset.to; if (!(to > 0)) return;
      b.textContent = "0";
      const dur = 800, start = performance.now() + 150 + i * 80;
      const tick = (now) => {
        const k = Math.min(1, Math.max(0, (now - start) / dur));
        b.textContent = Math.round(to * (1 - Math.pow(1 - k, 3)));
        if (k < 1) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
  }

  let joinLink = "";
  function dashboard(ev, s, v) {
    pointCalendar(ev, s); rotNow = v.rotation || [];
    if (v.open_meeting_id && !myWaits().some((w) => w.id === v.open_meeting_id)) {   // 내 모임 탭에서 다시 보고 마감할 수 있게
      saveWait({ id: v.open_meeting_id, kind: "meeting", host: true, title: ev.summary || "", weekday: (s && s.weekday) || "",
        time: s && s.start ? s.start.slice(11, 16) : "", place: ev.location || "",
        // '모임 다시 보기'용: 완료 화면에 보였던 내용 (이 브라우저에만 저장)
        detail: { start: (s && s.start) || "", end: (s && s.end) || "", link: safeUrl(ev.link) || "", meet: safeUrl(ev.meet) || "",
          follow_up: ev.follow_up || "", people: (v.group && +v.group.count_including_user) || 0, rotation: v.rotation || [] } });
    }
    const recruiting = v.target_size && v.group && v.target_size > (+v.group.count_including_user || 0);
    joinLink = recruiting && v.open_meeting_id ? `${location.origin}/?join=${encodeURIComponent(v.open_meeting_id)}` : "";
    const meet = safeUrl(ev.meet), link = safeUrl(ev.link);
    const when = s && s.start ? `매주 ${esc(s.weekday)} ${s.start.slice(11, 16)}` : "";
    // 한눈에 보이는 완료 알림: "모임이 만들어졌어요" + 날짜·인원·장소 (새 디자인에서만 보임, 예전 디자인은 app.css가 숨김)
    const firstDay = s && s.start ? (() => { const d = new Date(s.start.slice(0, 19)); return `${d.getMonth() + 1}월 ${d.getDate()}일 (${esc(s.weekday)}) ${s.start.slice(11, 16)}`; })() : "";
    const people = (v.group && +v.group.count_including_user) || 0;
    const placeName = String(ev.location || "").split(",")[0].trim();
    const hero = `<div class="dash-hero" role="status">
        <div class="dh-confetti" aria-hidden="true">${Array.from({ length: 14 }, (_, i) => `<i style="--i:${i}"></i>`).join("")}</div>
        <div class="dh-check" aria-hidden="true"><svg viewBox="0 0 52 52"><circle cx="26" cy="26" r="24"/><path d="M15 27l7.5 7.5L37.5 19"/></svg></div>
        <p class="dh-eyebrow">혼디가 모임을 만들었어요</p>
        <h2 class="dh-title">모임이 만들어졌어요!</h2>
        <p class="dh-sub">Google 캘린더에 <b>매주 반복 일정</b>으로 등록했어요${people ? ` · 함께하는 사람 <b>${esc(people)}명</b>` : ""}</p>
        <div class="dh-facts">
          ${firstDay ? `<div class="dh-fact"><span class="k">첫 모임</span><span class="v">${firstDay}</span></div>` : ""}
          ${people ? `<div class="dh-fact"><span class="k">참여 인원</span><span class="v">${esc(people)}명 확정</span></div>` : ""}
          ${placeName ? `<div class="dh-fact"><span class="k">장소</span><span class="v">${esc(placeName)}</span></div>` : ""}
          <div class="dh-fact"><span class="k">일정</span><span class="v">매주 4회</span></div>
        </div></div>`;
    const node = el(`<section class="dash" aria-label="모임 등록 결과">
      ${hero}
      ${workCard(people)}
      <article class="dash-head">
        <div class="dash-top"><div class="who">
          <div class="meta"><span class="pill done"><span class="ms fill" aria-hidden="true">event_available</span>Google 캘린더 등록 완료${when ? " · " + when : ""}</span>
            ${meet ? `<a class="mono" href="${esc(meet)}" target="_blank" rel="noopener">${esc(meet.replace(/^https?:\/\//, ""))}</a>` : ""}</div>
          <h2>${esc(nice(ev.summary))}</h2>
          <p class="muted">${s && s.start ? `첫 모임 ${s.start.slice(0, 10)} (${esc(s.weekday)}) ${s.start.slice(11, 16)}–${s.end.slice(11, 16)}` : ""}${ev.follow_up ? ` · 후속 확인 ${esc(ev.follow_up)}` : ""}</p>
        </div>
        <div class="dash-actions">${link ? `<a class="btn-primary" href="${esc(link)}" target="_blank" rel="noopener"><span class="ms" aria-hidden="true">open_in_new</span>캘린더에서 보기</a>` : ""}
          <button type="button" class="btn-secondary share"><span class="ms" aria-hidden="true">share</span><span class="t">모임 공유하기</span></button></div></div>
        <p class="host"><span class="ms" aria-hidden="true">event</span><b>일정 관리: 나</b> · 모임을 연 사람이라 시간·장소를 바꾸면 모두에게 알림이 가요.</p>
        ${rotationLine(v.rotation)}
        ${v.target_size && v.group && v.target_size > (+v.group.count_including_user || 0) ? `<p class="host recruit-line"><span class="ms" aria-hidden="true">group_add</span><b>지금 ${esc(v.group.count_including_user)}명 · ${esc(v.target_size - v.group.count_including_user)}자리 더 모집 중</b> · 기다리던 분께 먼저 초대를 보내고(수락하면 확정), 아래 모집글의 <b>참여 링크</b>로도 받을 수 있어요. 마지막 회차가 지나면 자동으로 마감돼요.
          ${v.open_meeting_id ? '<button type="button" class="ghost small close-recruit">모집 마감</button>' : ""}</p>` : ""}
        ${v.open_meeting_id ? '<p class="host live-count" role="status" hidden></p>' : ""}
        ${weeksStrip(s, ev)}
      </article>
      ${chatCard()}
      <div class="dash-grid">${venueCard(ev, v)}<div class="kit-slot"></div></div>
    </section>`);
    wireChat(node);
    // 진행자 룰렛은 자동으로 띄우지 않는다. 대신 모임이 만들어지면 요약 창을 크게 띄운다 (한 모임에 한 번)
    rouletteShown = true;
    const popKey = v.open_meeting_id || ev.link || ev.summary || "";
    if (popKey && !shownSummary.has(popKey)) {
      shownSummary.add(popKey);
      const entry = { title: ev.summary || "", weekday: (s && s.weekday) || "", place: ev.location || "",
        detail: { start: (s && s.start) || "", end: (s && s.end) || "", link: safeUrl(ev.link) || "", meet: safeUrl(ev.meet) || "",
          people: (v.group && +v.group.count_including_user) || 0, rotation: v.rotation || [] } };
      setTimeout(() => { if (node.isConnected) showMeeting(entry, null, true); }, 900);
    } else playWork(node);
    const rb = node.querySelector(".see-roulette"); if (rb) rb.addEventListener("click", () => showRoulette(v.rotation));
    const sb = node.querySelector(".share");
    sb.addEventListener("click", () => shareMeetup(sb, ev, s));
    // 모임을 연 사람 화면: 수락·취소로 바뀌는 인원을 20초마다 다시 읽는다 (화면에서 사라지면 멈춤)
    const lc = node.querySelector(".live-count");
    if (lc) {
      const tick = async () => {
        if (!node.isConnected) { clearInterval(timer); return; }
        try {
          const j = await (await fetch("/api/meetings?ids=" + encodeURIComponent(v.open_meeting_id))).json();
          const m = (j.items || [])[0]; if (!m) return;
          lc.innerHTML = `<span class="ms" aria-hidden="true">groups</span><b>지금 확정 ${esc(m.count)}명</b>`
            + (m.pending_n ? ` · 초대 답 기다리는 중 ${esc(m.pending_n)}명 (24시간 안에 답이 없으면 다음 분께)` : "")
            + ((m.apps || []).length ? ` · <b>참여 신청 ${esc(m.apps.length)}건</b>, 위쪽 <b>내 모임 → 답이 필요해요</b>에서 수락해 주세요` : "")
            + (m.below_min ? ` · <b class="warn-text">최소 ${esc(m.min_size)}명보다 적어요.</b>${m.reopened ? " 마감했던 모집을 다시 열어 기다리던 분께 초대를 보내고 있어요." : " 모집을 계속하고 있어요."}` : "")
            + (m.open === false ? " · 모집 마감" : "");
          lc.hidden = false;
        } catch { /* 다음 번에 */ }
      };
      const timer = setInterval(tick, 20000); setTimeout(tick, 1500);
    }
    const cr = node.querySelector(".close-recruit");
    if (cr) cr.addEventListener("click", async () => {
      cr.disabled = true;
      try {
        const r = await fetch("/api/meetings/" + encodeURIComponent(v.open_meeting_id) + "/close", { method: "POST" });
        if (!r.ok) throw new Error();
        joinLink = "";
        cr.closest(".recruit-line").innerHTML = '<span class="ms" aria-hidden="true">lock</span><b>모집 마감</b> · 참여 링크와 대기자 초대가 멈췄어요. 지금 인원으로 진행해요.';
        toast("모집을 마감했어요.");
      } catch { cr.disabled = false; toast("마감하지 못했어요. 잠시 뒤 다시 눌러 주세요."); }
    });
    const fb = feedbackBar("done"); if (fb.nodeType === 1) node.appendChild(fb);
    if (lastKit) node.querySelector(".kit-slot").replaceWith(kitCard(lastKit));
    else node.querySelector(".kit-slot").remove();
    return node;
  }

  // 오픈채팅방 (익명): 카카오는 방을 대신 만들어 주는 API가 없어서, 모임장이 만들고 링크를 붙여 넣으면 공유 글에 넣는다
  let chatLink = "";
  function chatCard() {
    return `<article class="card chat"><div class="card-head"><div><h3>연락은 익명 오픈채팅으로</h3>
      <p class="muted">전화번호·이메일은 주고받지 않아요. 오픈채팅은 프로필을 따로 써서 연락처가 드러나지 않아요.</p></div><span class="badge">선택</span></div>
      <ol class="chat-steps"><li>카카오톡 → 채팅 → <b>오픈채팅</b> → 만들기 → 그룹 채팅</li><li>방 이름은 모임 이름 그대로, 아래 모집글을 소개로 붙여 넣기</li><li>만든 방의 링크를 여기에 붙여 넣기</li></ol>
      <div class="chat-row"><input type="url" class="chat-link" inputmode="url" placeholder="https://open.kakao.com/o/..." aria-label="오픈채팅 링크">
      <button type="button" class="btn-secondary chat-save"><span class="ms" aria-hidden="true">link</span>링크 넣기</button></div>
      <p class="muted chat-msg" role="status"></p></article>`;
  }
  function wireChat(node) {
    const box = node.querySelector(".card.chat"); if (!box) return;
    const inp = box.querySelector(".chat-link"), msg = box.querySelector(".chat-msg");
    box.querySelector(".chat-save").addEventListener("click", () => {
      const v = inp.value.trim();
      if (!/^https:\/\/open\.kakao\.com\/[A-Za-z0-9/_\-?=&.]+$/.test(v)) { msg.textContent = "오픈채팅 링크(https://open.kakao.com/...)만 넣을 수 있어요."; return; }
      chatLink = v; msg.textContent = "넣었어요. '모임 공유하기'와 모집글 복사에 이 링크가 함께 들어가요.";
    });
  }

  function retryBanner(message, text) {   // 연결 오류 등: 같은 메시지를 다시 보내는 버튼
    const b = el(`<div class="banner danger retry" role="alert"><span>${esc(message)}</span>
      <button type="button" class="btn-secondary"><span class="ms" aria-hidden="true">refresh</span>다시 보내기</button></div>`);
    const btn = b.querySelector("button");
    btn.addEventListener("click", () => { if (busy) return; btn.disabled = true; send(text, { echo: false }); });
    return b;
  }

  // ── 1) 결과 평가 막대: 👍/👎 + 한마디(선택). 이름·연락처는 받지 않음 ──────
  function feedbackBar(stage) {
    if (fbShown) return document.createComment("fb");
    fbShown = true;
    const bar = el(`<div class="fb" role="group" aria-label="결과 평가">
      <span class="fb-q">이 결과가 도움이 됐나요?</span>
      <span class="fb-btns"><button type="button" class="fb-btn" data-r="up" aria-label="도움이 됐어요"><span class="ms" aria-hidden="true">thumb_up</span>도움 됐어요</button>
      <button type="button" class="fb-btn" data-r="down" aria-label="아쉬워요"><span class="ms" aria-hidden="true">thumb_down</span>아쉬워요</button></span></div>`);
    const post = (rating, comment = "") => fetch("/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId || "none", rating, comment, stage }) }).catch(() => {});
    bar.querySelectorAll(".fb-btn").forEach((b) => b.addEventListener("click", () => {
      const r = b.dataset.r; post(r);
      bar.innerHTML = `<span class="fb-q">고마워요! ${r === "up" ? "어떤 점이 좋았나요?" : "무엇이 아쉬웠나요?"} <span class="muted">(선택, 이름·연락처는 적지 마세요)</span></span>
        <span class="fb-more"><input type="text" maxlength="200" placeholder="한마디 남기기" aria-label="한마디"><button type="button" class="btn-secondary">보내기</button></span>`;
      const inp = bar.querySelector("input"), send2 = bar.querySelector("button");
      const done = () => { const c = inp.value.trim(); if (c) post(r, c); bar.innerHTML = '<span class="fb-q">의견 고마워요. 혼디를 다듬는 데 쓸게요.</span>'; };
      send2.addEventListener("click", done);
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); done(); } });
    }));
    return bar;
  }

  // ── 3) 인원 부족: 관심 등록 대기 (실패가 아니라 다음 모임의 시작으로) ─────
  function waitCard(g, registered, text) {   // 버튼 연결은 아래 document 이벤트에서
    const have = Math.max(1, +g.count_including_user || 1), need = Math.max(0, (+g.min_size || 3) - have);
    const dots = Array.from({ length: Math.max(+g.min_size || 3, have) }, (_, i) => `<i class="${i < have ? "on" : ""}"></i>`).join("");
    return el(`<div class="card wait"><p class="kicker">${registered ? "관심 등록 완료" : "아직 모이는 중"}</p>
      <h3>${need ? `${need}명만 더 모이면 첫 모임을 제안할게요` : "곧 첫 모임을 제안할게요"}</h3>
      <div class="wait-row"><span class="dots" aria-hidden="true">${dots}</span><span class="muted">지금 함께할 수 있는 사람 ${have}명 (나 포함) · 기준 ${esc(g.min_size || 3)}명</span></div>
      ${text ? `<div class="prose">${md(text)}</div>` : ""}
      <p class="muted">${registered ? "비슷한 관심사를 가진 분이 등록하면 혼디가 다시 모아 드려요." : "관심 등록을 원하면 '관심 등록해 줘'라고 보내 주세요."}</p>
      ${registered ? '<div class="btn-row"><button type="button" class="btn-secondary see-wait"><span class="ms" aria-hidden="true">hourglass_top</span>내 모임에서 보기</button></div>' : ""}</div>`);
  }

  // ── 2) 공유: 폰에서는 기본 공유 창(카카오톡 등), PC에서는 복사 ──────────
  function shareText(ev, s) {
    const when = s && s.start ? `${s.start.slice(0, 10)} (${s.weekday}) ${s.start.slice(11, 16)}부터 매주 4회` : "";
    const recruit = (kitEdit.recruit || splitKit(lastKit).recruit).trim();   // 사용자가 고친 모집글이 있으면 그것을 공유
    return [`[혼디] ${ev.summary}`, when && `일정: ${when}`, ev.location && `장소: ${ev.location}`,
      ev.meet && `온라인: ${ev.meet}`, chatLink && `오픈채팅: ${chatLink}`, joinLink && `참여 신청: ${joinLink}`, recruit].filter(Boolean).join("\n");
  }
  async function shareMeetup(btn, ev, s) {
    const text = shareText(ev, s); const t = btn.querySelector(".t");
    try {
      if (navigator.share) { await navigator.share({ title: ev.summary, text }); return; }
      await navigator.clipboard.writeText(text); t.textContent = "복사했어요";
    } catch (e) { if (e && e.name !== "AbortError") t.textContent = "공유하지 못했어요"; }
  }

  function banner(kind, text) { return el(`<div class="banner ${kind}" role="alert">${esc(text)}</div>`); }
  function showLastAction() { /* 막혔을 때(호출 제한 등) 다시 누를 수 있게 마지막 카드의 버튼을 되살린다 */
    const cards = log.querySelectorAll(".card.approve");
    const c = cards[cards.length - 1];
    if (!c) return;
    c.querySelectorAll("button").forEach((b) => (b.disabled = false));
  }

  // ── 입력 ───────────────────────────────────────
  form.addEventListener("submit", (e) => { e.preventDefault(); if (!input.value.trim()) return; const first = !log.children.length; if (first) { paused = null; $("#resume").hidden = true; } const t = first ? withRegion(input.value) : input.value; input.value = ""; fitInput(); resetSteps(); markUpTo(0); send(t); });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); } });
  // ── 메인 화면 활동 카드: 누르면 그 주제로 바로 찾기 시작 ──────
  // ── 지역 고르기: 제주는 시범 지역(가상 참가자 있음), 다른 지역은 검색 + 관심 등록까지 ──
  let region = "제주시";
  let acts = [];
  let served = true;   // 고른 지역에 가상 참가자가 있는가 (/api/activities가 알려 줌)
  const isPilot = (r) => /제주|애월|조천|한림|구좌|한경|서귀포|성산|표선|남원|안덕|대정|우도|추자/.test(r || "");   // 제주용 문장을 쓸지
  const regionLabel = (r) => (r || "").replace(/시$/, "");
  function actText(a) { return isPilot(region) ? a.text : (a.text_any || a.text).replaceAll("{r}", region); }
  function setRegion(r, chip) {
    region = (r || "").trim() || "제주시";
    document.querySelectorAll(".regions .chip").forEach((c) => { const on = !!chip && c.dataset.r === region; c.classList.toggle("on", on); c.setAttribute("aria-checked", on ? "true" : "false"); });
    $("#region-other").classList.toggle("on", !chip && !!r);
    $("#ex-title").textContent = `같이 해 볼 만한 활동 · ${regionLabel(region)}`;
    input.placeholder = isPilot(region) ? "예: 이번 AI 캠프 끝나도 에이전트와 바이브 코딩 공부를 계속하고 싶은데 제주엔 같이 할 사람이 없어요. 제주시, 평일 저녁 돼요."
      : `예: ${region}에서 평일 저녁에 배드민턴 같이 칠 사람을 찾고 있어요.`;
    loadActivities();
    if (!$("#browse").hidden) loadIdeas();
  }
  document.querySelectorAll(".regions .chip").forEach((c) => c.addEventListener("click", () => { $("#region-other").value = ""; setRegion(c.dataset.r, c); }));
  $("#region-other").addEventListener("change", (e) => { const v = e.target.value.trim(); if (v) setRegion(v, null); else setRegion("제주시", document.querySelector('.regions .chip[data-r="제주시"]')); });
  // 직접 쓴 문장에 지역이 없으면, 고른 지역을 붙여 보낸다 (제주 기본일 때는 그대로)
  function withRegion(t) {
    if (isPilot(region) && region === "제주시") return t;
    const name = regionLabel(region);
    return t.includes(name) ? t : `${t} (지역: ${region})`;
  }

  async function loadActivities() {
    try {
      const j = await (await fetch("/api/activities?region=" + encodeURIComponent(region))).json();
      acts = (j.items || []).map((a, i) => [a, i]).sort((x, y) => (likes(y[0]) - likes(x[0])) || (x[1] - y[1])).map(([a]) => a);
      served = j.served !== false;
      if (!served) $("#ex-title").textContent = `같이 해 볼 만한 활동 · ${regionLabel(region)} (아직 참가자가 없어 검색과 관심 등록까지)`;
      drawActivities();
    } catch { $("#examples").hidden = true; }
  }
  function drawActivities() {
    const box = $("#acts");
    {
      box.innerHTML = "";
      const pilot = isPilot(region);   // 제목·문장은 제주용/일반용, 관심 인원은 지역에 참가자가 있을 때만
      acts.forEach((a) => {
        const img = /^img\/[a-z]+\.jpg$/.test(a.image || "") ? a.image : "";
        const card = el(`<button type="button" class="act">
          ${img ? `<span class="act-img"><img src="${img}" alt="" loading="lazy" width="640" height="400"></span>` : ""}
          <span class="act-ic" aria-hidden="true"><span class="ms">${esc(a.icon)}</span></span>
          <span class="act-title">${esc(pilot ? a.title : (a.title_any || a.title))}</span><span class="act-sub">${esc(a.sub)}</span>
          ${served ? `<span class="act-meta"><span class="ms" aria-hidden="true">group</span>관심 ${esc(a.demo_count)}명</span>`
                  : `<span class="act-meta soon"><span class="ms" aria-hidden="true">travel_explore</span>검색 + 관심 등록</span>`}
          <span class="act-go">이걸로 찾기<span class="ms" aria-hidden="true">arrow_forward</span></span></button>`);
        card.addEventListener("click", () => { if (busy) return; input.value = actText(a); form.requestSubmit(); });
        if (likes(a)) card.querySelector(".act-title").insertAdjacentHTML("afterend", '<span class="mine-tag">내 관심사</span>');
        box.appendChild(card);
      });
    }
  }

  // ── 설정: 관심사·기본 지역·편한 시간 (이 브라우저에만 저장. 직접 쓴 문장은 바꾸지 않음) ──
  const PRESET_INTERESTS = ["AI 에이전트", "바이브 코딩", "데이터 분석", "러닝", "배드민턴", "풋살", "클라이밍", "등산·오름", "산책",
    "독서 모임", "영화", "보드게임", "사진", "그림", "언어 교환", "우쿨렐레", "플로깅"];
  const PRESET_REGIONS = [["제주시", "제주"], ["서울", "서울"], ["부산", "부산"], ["인천", "인천"]];
  const PRESET_TIMES = ["평일 저녁", "평일 낮", "주말 오전", "주말 오후"];
  let prefMem = null;
  let prefsPending = false;   // 대화 중에 바꾼 기본 지역: 처음 화면으로 갈 때 적용
  function prefs() {
    try { return JSON.parse(localStorage.getItem("hondi_prefs") || "null") || prefMem || {}; } catch { return prefMem || {}; }
  }
  function savePrefs(p) { prefMem = p; try { localStorage.setItem("hondi_prefs", JSON.stringify(p)); } catch { /* 메모리에만 */ } }
  const normK = (x) => String(x || "").replace(/[\s·]/g, "").toLowerCase();
  function likes(item) {   // 카드가 내 관심사와 겹치는가 (카드의 keys·제목에서 찾음)
    const mine = (prefs().interests || []).flatMap((x) => String(x).split("·")).map(normK).filter(Boolean);
    if (!mine.length) return false;
    const hay = [...(item.keys || []), item.title || "", item.title_any || ""].map(normK);
    // 한 글자 관심사(예: 춤)는 정확히 같을 때만 (영 → 영화·영어처럼 너무 넓게 겹치지 않게)
    return mine.some((m) => hay.some((h) => (m.length < 2 ? h === m : h.includes(m) || (h.length >= 2 && m.includes(h)))));
  }
  function quickText(one) {   // 관심사 하나로만 찾는다 (여러 개를 한 문장에 넣으면 서로 다른 활동이 한 모임으로 섞임)
    const t = (prefs().times || []).join(", ");
    return `${region}에서 ${t ? t + "에 " : ""}${one} 같이 할 사람을 찾고 있어요.`;
  }
  function syncQuick() {
    const b = $("#quick-mine"), n = (prefs().interests || []).length;
    b.hidden = !n;
    if (n) b.querySelector(".t").textContent = n === 1 ? `내 관심사로 찾기 · ${prefs().interests[0]}` : `내 관심사로 찾기 (${n}개 중 고르기)`;
    $("#quick-pick").hidden = true;
  }
  $("#quick-mine").addEventListener("click", () => {
    if (busy || log.children.length) return;
    const list = prefs().interests || [];
    if (list.length === 1) { input.value = quickText(list[0]); form.requestSubmit(); return; }
    const pick = $("#quick-pick");   // 여러 개면 하나를 고르게 펼친다
    if (!pick.hidden) { pick.hidden = true; return; }
    pick.innerHTML = '<span class="muted">어떤 걸로 찾을까요?</span>' + list.map((x) => `<button type="button" class="chip" data-v="${esc(x)}">${esc(x)}</button>`).join("");
    pick.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => { pick.hidden = true; input.value = quickText(c.dataset.v); form.requestSubmit(); }));
    pick.hidden = false;
  });
  function chipSet(box, list, picked, multi) {
    box.innerHTML = list.map(([v, label]) => `<button type="button" class="chip${picked.includes(v) ? " on" : ""}" role="${multi ? "checkbox" : "radio"}"
      aria-checked="${picked.includes(v)}" data-v="${esc(v)}">${esc(label)}</button>`).join("");
    box.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => {
      if (!multi) box.querySelectorAll(".chip").forEach((x) => { x.classList.remove("on"); x.setAttribute("aria-checked", "false"); });
      const on = multi ? !c.classList.contains("on") : true;
      c.classList.toggle("on", on); c.setAttribute("aria-checked", String(on));
      if (!multi) $("#set-region-other").value = "";
    }));
  }
  const picked = (id) => [...document.querySelectorAll(`#${id} .chip.on`)].map((c) => c.dataset.v);
  function openSettings() {
    const p = prefs(), mine = p.interests || [];
    chipSet($("#set-interests"), [...new Set([...PRESET_INTERESTS, ...mine])].map((x) => [x, x]), mine, true);
    const reg = p.region || "제주시", preset = PRESET_REGIONS.some(([v]) => v === reg);
    chipSet($("#set-region"), PRESET_REGIONS, preset ? [reg] : [], false);
    $("#set-region-other").value = preset ? "" : reg;
    chipSet($("#set-times"), PRESET_TIMES.map((x) => [x, x]), p.times || [], true);
    $("#settings").showModal();
  }
  $("#settings-btn").addEventListener("click", openSettings);
  $("#set-region-other").addEventListener("input", (e) => { if (e.target.value.trim()) document.querySelectorAll("#set-region .chip").forEach((x) => { x.classList.remove("on"); x.setAttribute("aria-checked", "false"); }); });
  function addInterest() {
    const inp = $("#set-interest-new"), v = inp.value.trim().replace(/[<>"]/g, "").slice(0, 20);
    if (!v) return;
    const box = $("#set-interests");
    if (![...box.querySelectorAll(".chip")].some((c) => c.dataset.v === v)) {
      const cur = picked("set-interests");
      chipSet(box, [...new Set([...PRESET_INTERESTS, ...cur, v, ...[...box.querySelectorAll(".chip")].map((c) => c.dataset.v)])].map((x) => [x, x]), [...cur, v], true);
    }
    inp.value = "";
  }
  $("#set-interest-add").addEventListener("click", addInterest);
  $("#set-interest-new").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); addInterest(); } });
  $("#settings").addEventListener("close", () => {
    if ($("#settings").returnValue !== "save") return;
    const other = $("#set-region-other").value.trim().slice(0, 20);
    const p = { interests: picked("set-interests").slice(0, 8), region: other || picked("set-region")[0] || "제주시", times: picked("set-times") };
    savePrefs(p);
    if (log.children.length) { prefsPending = true; syncQuick(); toast("저장했어요. 기본 지역은 새 대화부터 적용돼요."); }
    else { applyPrefs(); toast("설정을 저장했어요."); }
  });
  function applyPrefs() {   // 기본 지역으로 맞추고 (대화 중이 아닐 때만), 추천 순서·빠른 찾기 갱신
    const p = prefs();
    if (p.region && !log.children.length) {
      const chip = document.querySelector(`.regions .chip[data-r="${CSS.escape(p.region)}"]`);
      $("#region-other").value = chip ? "" : p.region;
      setRegion(p.region, chip);   // 활동 카드·둘러보기도 다시 불러옴
    } else { drawActivities(); if (!$("#browse").hidden) loadIdeas(); }
    syncQuick();
  }
  const firstPrefs = prefs();
  if (firstPrefs.region && firstPrefs.region !== "제주시") applyPrefs(); else { loadActivities(); syncQuick(); }

  // ── 둘러보기 화면: 활동 카드를 한 장씩 넘기며 고르기 (오른쪽=이걸로 찾기, 왼쪽=넘기기, 키보드 ← →) ──
  let ideas = [], ideaAt = 0, ideaRegion = null;
  const stage = $("#deck-stage");
  function liveDot(on) {   // 모임 찾기가 도는 동안 '같이 할 사람 찾기' 탭에 점을 띄운다 (둘러보기 중에도 진행 중임을 알 수 있게)
    const t = $("#view-make"); let d = t.querySelector(".live");
    if (on && !d) { d = document.createElement("span"); d.className = "live"; d.setAttribute("aria-label", "진행 중"); t.appendChild(d); }
    if (!on && d) d.remove();
    if (!on && !$("#browse").hidden && $("#deck-note").textContent.includes("찾는 중")) deckNote('모임 찾기가 끝났어요. <button type="button" class="go-make">결과 보기</button>');
  }
  function setView(view) {   // false/"make" = 같이 할 사람 찾기, true/"browse" = 둘러보기, "wait" = 내 모임
    const v = view === true ? "browse" : view === false ? "make" : view;
    armed = false; if (v !== "browse") deckNote("");
    document.body.classList.toggle("browsing", v !== "make");
    $("#browse").hidden = v !== "browse"; $("#waitview").hidden = v !== "wait";
    [["#view-make", "make"], ["#view-browse", "browse"], ["#view-wait", "wait"]].forEach(([id, k]) => {
      $(id).classList.toggle("on", v === k); $(id).setAttribute("aria-selected", String(v === k));
    });
    window.scrollTo(0, 0);
    if (v === "browse") { if (ideaRegion !== region) loadIdeas(); else stage.focus(); }
    if (v === "wait") { waitTabPicked = false; drawWaits(); }
  }
  $("#view-make").addEventListener("click", () => setView(false));
  $("#view-browse").addEventListener("click", () => setView(true));
  $("#view-wait").addEventListener("click", () => setView("wait"));

  // ── 내 참여 대기 (로그인이 없어 이 브라우저에 대기 번호를 기억한다. 저장이 막힌 환경이면 이번 화면에서만) ──
  let waitMem = [];
  let preferHostNext = false;   // '모임장으로 다시 찾기'로 시작했으면 역할 카드에서 모임장을 미리 골라 둔다
  function myWaits() { try { return JSON.parse(localStorage.getItem("hondi_waits") || "[]"); } catch { return waitMem; } }
  function storeWaits(list) { waitMem = list; try { localStorage.setItem("hondi_waits", JSON.stringify(list)); } catch { /* 메모리에만 */ } syncWaitCount(); }
  function saveWait(e) { storeWaits([{ ...e, sid: e.sid || sessionId }, ...myWaits().filter((w) => w.id !== e.id)].slice(0, 20)); }
  let fallbackText = "";   // 예전 대화가 만료됐을 때 대신 보낼 문장 (그때만 처음부터 다시 찾기)
  function syncWaitCount() { const n = myWaits().length, c = $("#wait-count"); c.textContent = String(n); c.hidden = !n; }
  // 답이 필요한 초대가 있으면 탭 배지를 강조 (처음 열 때와 1분마다 확인)
  function syncAlert(n) { const c = $("#wait-count"); c.classList.toggle("alert", n > 0); c.title = n > 0 ? `답이 필요한 초대 ${n}건` : ""; }
  async function checkInvites() {   // 받은 초대 + 내 모임에 온 참여 신청
    const w = myWaits();
    const ids = w.filter((x) => x.kind !== "meeting").map((x) => encodeURIComponent(x.id)).join(",");
    const hosts = w.filter((x) => x.kind === "meeting" && x.host).map((x) => encodeURIComponent(x.id)).join(",");
    if (!ids && !hosts) { syncAlert(0); return; }
    let n = 0;
    try {
      if (ids) n += ((await (await fetch("/api/waitlist?ids=" + ids)).json()).items || []).filter((x) => x.status === "invited").length;
      if (hosts) n += ((await (await fetch("/api/meetings?ids=" + hosts)).json()).items || []).reduce((t, m) => t + ((m.apps || []).length), 0);
      syncAlert(n);
    } catch { /* 다음 번에 */ }
  }
  setTimeout(checkInvites, 1500); setInterval(checkInvites, 60000);
  syncWaitCount();
  document.addEventListener("click", (e) => { if (e.target.closest && e.target.closest(".see-wait")) setView("wait"); });
  // 나중에 들어온 사람도 남은 회차 진행을 맡는다: 전체 순서를 짧게 보여 줌
  function myTurns(rot) {
    if (!rot || !rot.length) return "";
    return `<p class="muted"><span class="ms" aria-hidden="true">casino</span> 진행 순서 · ${rot.map((n, i) => `${i + 1}회 ${esc(n)}`).join(" → ")}</p>`;
  }
  function noteLine(n) {
    if (n === "invite_expired") return '<p class="muted"><span class="ms" aria-hidden="true">schedule</span> 받은 초대에 24시간 동안 답이 없어 자리가 다음 분께 넘어갔어요. 계속 대기 중이에요.</p>';
    if (n === "invite_cancelled") return '<p class="muted"><span class="ms" aria-hidden="true">info</span> 받은 초대는 모임장이 모집을 마감해서 취소됐어요. 계속 대기 중이에요.</p>';
    if (n === "meeting_lost") return '<p class="muted"><span class="ms" aria-hidden="true">info</span> 초대받았던 모임 정보가 사라져서 (시연 서버가 다시 시작됨) 다시 대기 중이에요.</p>';
    return "";
  }
  const waitTitle = (w) => `${(w.interests || []).join("·") || "관심사"} · ${w.region || ""}`;
  let waitTab = "", waitTabPicked = false;   // 내 모임 안의 탭 (사용자가 고르면 비어 있어도 그 탭을 유지)
  // 화면에 보이는 모임 이름에서는 캘린더 구분용 머리말 "[혼디]"를 뺀다 (캘린더 일정 제목은 그대로)
  const nice = (t) => String(t || "").replace(/^\s*\[혼디\]\s*/, "");
  const mapUrl = (q) => "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(q);
  // 모임 요약 창 (iOS 시트 모양): 막 만들어졌을 때 자동으로, 또는 내 모임 → '모임 다시 보기'
  function showMeeting(w, lm, fresh) {
    const d = w.detail || {};
    const st = d.start ? new Date(d.start.slice(0, 19)) : null;
    const day = (x) => `${x.getMonth() + 1}월 ${x.getDate()}일 (${DAYS[x.getDay()]})`;
    const people = +(lm && lm.count) || d.people || 0;
    const place = String(w.place || "").split(",")[0].trim();
    const rot = (lm && lm.rotation && lm.rotation.length ? lm.rotation.map((n) => (n === "모임장" ? "나" : n)) : d.rotation) || [];
    const time = d.start ? `${d.start.slice(11, 16)}${d.end ? "–" + d.end.slice(11, 16) : ""}` : "";
    const weeks = st ? [0, 1, 2, 3].map((i) => { const x = new Date(st); x.setDate(x.getDate() + 7 * i);
      const tag = i === 0 ? "첫 모임" : i === 2 ? "후속 확인" : `${i + 1}회차`;
      return `<li class="${i === 0 ? "first" : i === 2 ? "follow" : ""}"><span class="d">${x.getMonth() + 1}/${x.getDate()}</span><span class="t">${tag}</span>${rot[i] ? `<span class="r">진행 ${esc(rot[i])}</span>` : ""}</li>`; }).join("") : "";
    const ov = el(`<div class="roulette meet-modal${fresh ? " fresh" : ""}" role="dialog" aria-modal="true" aria-label="${fresh ? "모임이 만들어졌어요" : "내가 연 모임"}">
      <div class="rl-box mm-sheet">
        <div class="mm-top">
          <button type="button" class="mm-x" aria-label="닫기">✕</button>
          <div class="mm-badge" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M6 12.5l4 4L18 8.5"/></svg></div>
          <p class="mm-eyebrow">${fresh ? "Google 캘린더 등록 완료" : "내가 연 모임"}</p>
          <h2>${fresh ? "모임이 만들어졌어요!" : esc(nice(w.title) || "모임")}</h2>
          ${fresh ? `<p class="mm-name">${esc(nice(w.title))}</p>` : ""}
          <div class="mm-facts">
            ${st ? `<div><span class="k">첫 모임</span><span class="v">${day(st)} ${esc(d.start.slice(11, 16))}</span></div>` : ""}
            <div><span class="k">인원</span><span class="v">${people ? esc(people) + "명 확정" : "확인 중"}</span></div>
            ${place ? `<div><span class="k">장소</span><a class="v mm-map" href="${esc(mapUrl(w.place || place))}" target="_blank" rel="noopener" title="Google 지도에서 보기">${esc(place)}<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 17L17 7M9 7h8v8"/></svg></a></div>` : ""}
            <div><span class="k">반복</span><span class="v">매주 ${esc(w.weekday || "")} · 4회</span></div>
          </div>
        </div>
        <div class="mm-bottom">
          ${weeks ? `<ol class="mm-weeks">${weeks}</ol>` : ""}
          <div class="mm-actions">${d.link ? `<a class="btn-primary mm-cal" href="${esc(d.link)}" target="_blank" rel="noopener">Google 캘린더에서 보기</a>` : ""}
            ${d.meet ? `<a class="ghost" href="${esc(d.meet)}" target="_blank" rel="noopener">Meet</a>` : ""}
            ${rot.length ? '<button type="button" class="ghost mm-rl">진행자 뽑기</button>' : ""}
            <button type="button" class="ghost mm-close">${fresh ? "확인" : "닫기"}</button></div>
        </div></div></div>`);
    document.body.appendChild(ov);
    const close = () => {
      ov.remove();
      if (fresh) {   // 막 만들어진 모임: 창을 닫으면 '모임이 만들어졌어요' 완료 화면이 화면 맨 위에 오게
        const dash = [...document.querySelectorAll("#log .dash")].pop();
        if (dash) requestAnimationFrame(() => panToWork(dash));
      }
    };
    ov.querySelector(".mm-close").addEventListener("click", close);
    ov.querySelector(".mm-x").addEventListener("click", close);
    ov.addEventListener("click", (e) => { if (e.target === ov) close(); });
    const rb = ov.querySelector(".mm-rl"); if (rb) rb.addEventListener("click", () => { close(); showRoulette(rot); });
    ov.querySelector(".mm-close").focus();
  }

  async function drawWaits() {
    const box = $("#wait-list"); const mine = myWaits();
    if (!mine.length) { box.innerHTML = '<p class="muted">아직 모임이 없어요. 모임을 열거나, 참여 신청하거나, <b>참여만 할래요</b>로 기다리면 여기에 모여요.</p>'; syncAlert(0); return; }
    let missing = []; const live = {};
    const ids = (k) => mine.filter((w) => (w.kind === "meeting") === k).map((w) => encodeURIComponent(w.id)).join(",");
    try {
      const a = ids(false) ? await (await fetch("/api/waitlist?ids=" + ids(false))).json() : { missing: [] };
      const b = ids(true) ? await (await fetch("/api/meetings?ids=" + ids(true))).json() : { missing: [] };
      missing = [...(a.missing || []), ...(b.missing || [])];
      (a.items || []).forEach((x) => { live[x.id] = x; });
      (b.items || []).forEach((x) => { live[x.id] = x; });
    } catch { /* 목록만 보여 줌 */ }
    box.innerHTML = "";
    // 묶음(탭): 답이 필요해요 → 내가 연 모임 → 참여하는 모임 → 기다리는 중 → 지난 기록
    const GROUPS = [["answer", "답이 필요해요", "받은 초대와, 내 모임에 온 참여 신청이에요. 24시간 안에 답하지 않으면 자리가 다음 분께 넘어가요."], ["host", "내가 연 모임", ""],
      ["joined", "참여하는 모임", ""], ["waiting", "기다리는 중", "사람이 모이거나 같은 모임이 열리면 초대가 와요. 7일 동안 다시 찾지 않으면 정리돼요."], ["past", "지난 기록", ""]];
    const bucket = Object.fromEntries(GROUPS.map(([k]) => [k, []]));
    const put = (k, node) => bucket[k].push(node);
    mine.forEach((w) => {
      const gone = missing.includes(w.id);
      if (w.kind === "meeting" && w.host) {   // 내가 연 모임
        const lm = live[w.id] || {};
        const hc = el(`<article class="wait-item"><span class="badge">${gone ? "끝난 모임" : lm.open === false ? "모집 마감" : "내가 연 모임"}</span><h3>${esc(nice(w.title) || "모임")}</h3>
          <p class="muted">매주 ${esc(w.weekday || "")} ${esc(w.time || "")} · ${esc(w.place || "장소 확정 전")}${gone ? " · 모임 기록이 정리됐어요 (마지막 회차가 지났거나 시연 서버가 다시 시작됨)"
            : ` · 확정 ${esc(lm.count || "?")}명${lm.pending_n ? ` · 초대 답 기다리는 중 ${esc(lm.pending_n)}명` : ""}${(lm.apps || []).length ? ` · <b>참여 신청 ${esc(lm.apps.length)}건 수락 대기</b>` : ""}`}</p>
          ${lm.below_min ? `<p class="muted"><b class="warn-text">최소 ${esc(lm.min_size)}명보다 적어요.</b> ${lm.reopened ? "마감했던 모집을 다시 열었어요." : "모집을 계속하고 있어요."}</p>` : ""}
          ${myTurns((lm.rotation || []).map((n) => (n === "모임장" ? "나" : n)))}
          <div class="btn-row">${w.detail ? '<button type="button" class="btn-primary see-meet">모임 다시 보기</button>' : ""}${!gone && lm.open !== false ? '<button type="button" class="btn-secondary close-it">모집 마감</button>' : ""}
          <button type="button" class="ghost cancel">목록에서 지우기</button></div></article>`);
        const hs = gone ? null : safetyBox(w.id, lm.members, true, drawWaits);
        if (hs) hc.insertBefore(hs, hc.querySelector(".btn-row"));
        const sm = hc.querySelector(".see-meet");
        if (sm) sm.addEventListener("click", () => showMeeting(w, lm));
        const ci = hc.querySelector(".close-it");
        if (ci) ci.addEventListener("click", async () => {
          ci.disabled = true;
          try { const r = await fetch("/api/meetings/" + encodeURIComponent(w.id) + "/close", { method: "POST" }); if (!r.ok) throw new Error(); toast("모집을 마감했어요."); }
          catch { toast("마감하지 못했어요. 잠시 뒤 다시 눌러 주세요."); }
          drawWaits();
        });
        hc.querySelector(".cancel").addEventListener("click", () => { storeWaits(myWaits().filter((x) => x.id !== w.id)); drawWaits(); });
        if (!gone) (lm.apps || []).forEach((a) => {   // 내 모임에 온 참여 신청: 모임장이 수락·거절
          const ac = el(`<article class="wait-item"><span class="badge">참여 신청</span><h3>${esc(a.name)} 님이 함께하고 싶어 해요</h3>
            <p class="muted">${esc(nice(w.title) || "모임")} · ${esc(a.at)} 신청 · 수락하면 인원과 진행 순서에 들어가요. 24시간 안에 답이 없으면 신청이 풀려요.</p>
            <div class="btn-row"><button type="button" class="btn-primary yes">수락</button><button type="button" class="ghost no">거절</button></div></article>`);
          const decide = async (accept) => {
            ac.querySelectorAll("button").forEach((b) => (b.disabled = true));
            try {
              const r = await fetch("/api/meetings/" + encodeURIComponent(w.id) + "/applications/" + encodeURIComponent(a.id),
                { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ accept }) });
              const j = await r.json();
              toast(j.ok ? (accept ? `${a.name} 님을 모임에 들였어요.` : "신청을 거절했어요. 자리는 다음 분께 넘어가요.") : "이미 처리됐거나 풀린 신청이에요.");
            } catch { toast("처리하지 못했어요. 잠시 뒤 다시 눌러 주세요."); }
            drawWaits(); checkInvites();
          };
          ac.querySelector(".yes").addEventListener("click", () => decide(true));
          ac.querySelector(".no").addEventListener("click", () => decide(false));
          put("answer", ac);
        });
        put(gone ? "past" : "host", hc); return;
      }
      if (w.kind === "meeting") {   // 참여 신청한 열린 모임
        const lm = live[w.id] || {};
        const closed = lm.id && lm.open === false;
        const ap = lm.my_app || "pending";   // pending 수락 대기 / accepted 확정 / rejected·expired·cancelled 끝
        const ended = gone || ["rejected", "expired", "cancelled", "removed"].includes(ap);
        const badge = { accepted: "참여 확정", rejected: "이번엔 함께 못 해요", expired: "답을 못 받았어요", cancelled: "신청 취소함", removed: "모임에서 빠졌어요" }[ap] || (closed ? "모집 끝남" : "수락 대기");
        const note = gone ? " · 모임 기록이 정리됐어요 (마지막 회차가 지났거나 시연 서버가 다시 시작됨)"
          : { accepted: " · 모임장이 수락했어요. 캘린더 초대를 확인해 주세요",
              rejected: " · 모임장이 이번 신청은 받지 않았어요. 비슷한 모임을 다시 찾아볼 수 있어요",
              expired: " · 모임장이 24시간 안에 답하지 않아 신청이 풀렸어요",
              cancelled: " · 신청을 취소했어요",
              removed: " · 모임장이 이 모임에서 빼기로 했어요" }[ap] || " · 모임장이 수락하면 확정돼요 (24시간 안에 답이 없으면 풀려요)";
        const mc = el(`<article class="wait-item"><span class="badge">${esc(badge)}</span><h3>${esc(nice(w.title) || "모임")}</h3>
          <p class="muted">매주 ${esc(w.weekday)} ${esc(w.time)} · ${esc(w.place || "장소 확정 전")}${note}${lm.count && !ended ? ` · 지금 확정 ${esc(lm.count)}명` : ""}</p>
          ${myTurns(lm.rotation)}
          <div class="btn-row"><button type="button" class="ghost cancel">${ended ? "목록에서 지우기" : ap === "accepted" ? "참여 취소" : "참여 신청 취소"}</button></div></article>`);
        const ms = ended || ap !== "accepted" ? null : safetyBox(w.id, lm.members, false, drawWaits);
        if (ms) mc.insertBefore(ms, mc.querySelector(".btn-row"));
        mc.querySelector(".cancel").addEventListener("click", async () => {
          if (!ended) { try { await fetch("/api/meetings/" + encodeURIComponent(w.id) + "/join", { method: "DELETE" }); } catch { /* 목록에서는 지운다 */ } }
          storeWaits(myWaits().filter((x) => x.id !== w.id)); drawWaits();
        });
        put(ended ? "past" : "joined", mc); return;
      }
      const st = live[w.id] && live[w.id].status;
      if (st === "closed" || (gone && w.kind !== "meeting")) {   // 정리된 대기: 이유를 보여 주고 목록에서만 지움
        const why = { settled: "같은 조건으로 모임을 열었거나 다른 모임 참여가 정해져서 정리했어요.",
          wait_expired: "7일 동안 다시 찾지 않아 대기를 정리했어요. 다시 찾으면 새로 대기에 올라가요.",
          blocked: "함께하는 분들의 신고로 지금은 매칭에 들어갈 수 없어요." }[live[w.id] && live[w.id].note]
          || "대기 기록이 정리됐어요 (오래됐거나 시연 서버가 다시 시작됨).";
        const cc = el(`<article class="wait-item"><span class="badge">정리됨</span><h3>${esc(waitTitle(w))}</h3><p class="muted">${esc(why)}</p>
          <div class="btn-row"><button type="button" class="btn-secondary again"><span class="ms" aria-hidden="true">search</span>다시 찾아보기</button>
          <button type="button" class="ghost cancel">목록에서 지우기</button></div></article>`);
        cc.querySelector(".cancel").addEventListener("click", () => { storeWaits(myWaits().filter((x) => x.id !== w.id)); drawWaits(); });
        cc.querySelector(".again").addEventListener("click", () => {
          if (busy) return;
          storeWaits(myWaits().filter((x) => x.id !== w.id));
          setView(false); goHome();
          input.value = `${w.region || ""}에서 ${(w.availability || []).join(", ") || "평일 저녁"}에 ${(w.interests || []).join(", ")} 같이 할 사람을 찾고 있어요.`;
          form.requestSubmit();
        });
        put("past", cc); return;
      }
      const inv = st === "invited" || st === "joined" ? live[w.id].meeting || {} : null;
      if (inv) {   // 누군가 같은 조건으로 모임을 열어 이 대기자에게 자리를 잡아 둠 (수락해야 확정, 거절하면 다음 대기자에게)
        const ok = st === "joined";
        const ic = el(`<article class="wait-item"><span class="badge">${ok ? "참여 확정" : "초대가 왔어요"}</span><h3>${esc(inv.title || waitTitle(w))}</h3>
          <p class="muted">매주 ${esc(inv.weekday || "")} ${esc(inv.time || "")} · ${esc(inv.place || "장소 확정 전")}
            · ${ok ? "모임을 연 분의 캘린더 초대를 확인해 주세요" : "자리를 잡아 뒀어요. 수락하면 확정되고, 거절하면 다음 분께 넘어가요"}</p>
          ${!ok && live[w.id].expires ? `<p class="muted"><span class="ms" aria-hidden="true">schedule</span> <b>${esc(live[w.id].expires.slice(5).replace("-", "/"))}까지</b> 답이 없으면 자리가 다음 분께 넘어가요.</p>` : ""}
          <p class="err" hidden></p>
          <div class="btn-row">${ok ? '<button type="button" class="ghost no">참여 취소</button>'
            : '<button type="button" class="btn-primary yes">수락</button><button type="button" class="ghost no">거절</button>'}</div></article>`);
        const err = (t) => { const e = ic.querySelector(".err"); e.textContent = t; e.hidden = false; };
        const yes = ic.querySelector(".yes");
        if (yes) yes.addEventListener("click", async () => {
          yes.disabled = true;
          try {
            const r = await (await fetch("/api/waitlist/" + encodeURIComponent(w.id) + "/accept", { method: "POST" })).json();
            if (!r.ok) { err(r.reason === "gone" ? "모임이 닫혔어요. 다시 대기로 돌아갈게요." : "초대가 만료됐어요."); yes.disabled = false; }
            else toast("참여가 확정됐어요.");
            drawWaits();
          } catch { yes.disabled = false; err("잠시 뒤 다시 눌러 주세요."); }
        });
        ic.querySelector(".no").addEventListener("click", async (e) => {
          e.target.disabled = true;
          try { await fetch("/api/waitlist/" + encodeURIComponent(w.id) + "/decline", { method: "POST" }); } catch { /* 다시 그림 */ }
          toast(ok ? "참여를 취소했어요. 다시 대기 중이에요." : "초대를 거절했어요. 자리는 다음 분께 넘어가고, 나는 계속 대기해요.");
          drawWaits();
        });
        put(ok ? "joined" : "answer", ic); return;
      }
      const canOpen = w.reason === "chose";   // 사람은 모였는데 모임장을 안 맡은 경우에만 '바로 열 수 있어요'
      const card = el(`<article class="wait-item"><span class="badge">${w.status === "invited" ? "초대가 왔어요" : canOpen ? "대기" : "사람 모으는 중"}</span><h3>${esc(waitTitle(w))}</h3>
        <p class="muted">${esc((w.availability || []).join(", "))}${w.created ? ` · ${esc(w.created)} 등록` : ""}${gone ? " · 대기 정보가 만료됐어요 (시연 서버가 다시 시작됨)" : ""}</p>
        ${noteLine(live[w.id] && live[w.id].note)}
        ${gone ? "" : canOpen ? '<p class="nudge small-nudge"><span class="ms" aria-hidden="true">campaign</span>함께할 사람은 이미 있어요. <b>내가 열면 바로 시작돼요.</b></p>'
          : '<p class="muted">아직 함께할 사람이 모자라요. 비슷한 분이 등록하면 혼디가 알려 드려요.</p>'}
        <div class="btn-row"><button type="button" class="btn-secondary again"><span class="ms" aria-hidden="true">${canOpen ? "flag" : "search"}</span>${canOpen ? "내가 모임 열기" : "사람이 생겼는지 다시 찾아보기"}</button>
        <button type="button" class="ghost cancel">${gone ? "목록에서 지우기" : "대기 취소"}</button></div></article>`);
      card.querySelector(".cancel").addEventListener("click", async () => {
        if (!gone) { try { await fetch("/api/waitlist/" + encodeURIComponent(w.id), { method: "DELETE" }); } catch { /* 목록에서는 지운다 */ } }
        storeWaits(myWaits().filter((x) => x.id !== w.id)); drawWaits();
      });
      card.querySelector(".again").addEventListener("click", () => {
        if (busy) return;
        const again = `${w.region || ""}에서 ${(w.availability || []).join(", ") || "평일 저녁"}에 ${(w.interests || []).join(", ")} 같이 할 사람을 찾고 있어요.`;
        if (canOpen && w.sid) {   // 사람은 이미 모였던 대화: 찾기를 다시 하지 않고 그 대화에서 바로 모임장 카드로
          setView(false); goHome();
          storeWaits(myWaits().filter((x) => x.id !== w.id));
          sessionId = w.sid; fallbackText = again; preferHostNext = true; startMode(true);
          add(el(`<div class="card slim"><p class="kicker">역할 바꾸기</p><p><b>${esc(waitTitle(w))}</b> 대기에서 내가 모임을 열어요. 검색은 다시 하지 않고 지금 기다리는 분들로 바로 맞춰요.</p></div>`));
          markUpTo(3); send("모임장으로 열래요");
          return;
        }
        setView(false); goHome(); preferHostNext = canOpen;
        // 다시 찾으면 예전 대기는 뺀다 (여전히 사람이 모자라면 결과에서 새로 대기에 올라가므로 두 번 쌓이지 않게)
        storeWaits(myWaits().filter((x) => x.id !== w.id));
        try { fetch("/api/waitlist/" + encodeURIComponent(w.id), { method: "DELETE" }); } catch { /* 무시 */ }
        input.value = again;
        form.requestSubmit();
      });
      put("waiting", card);
    });
    // 탭 안의 탭: 한 번에 한 묶음만 보여 준다. 처음엔 답이 필요한 초대 → 내가 연 모임 → … 중 내용이 있는 첫 묶음
    const EMPTY = { answer: "받은 초대가 없어요.", host: "아직 연 모임이 없어요. 사람이 모이면 모임장으로 열 수 있어요.",
      joined: "참여하는 모임이 없어요. 초대를 수락하거나 모집글의 참여 링크로 신청하면 여기에 와요.",
      waiting: "기다리는 대기가 없어요. 사람이 모자랄 때 대기하면 여기에 와요.", past: "지난 기록이 없어요." };
    if (!bucket[waitTab] || (!bucket[waitTab].length && !waitTabPicked)) waitTab = (GROUPS.find(([k]) => bucket[k].length) || GROUPS[0])[0];
    const bar = el(`<div class="sub-tabs" role="tablist" aria-label="내 모임 나누어 보기">${GROUPS.map(([k, title]) =>
      `<button type="button" role="tab" class="sub-tab${k === waitTab ? " on" : ""}${k === "answer" && bucket[k].length ? " alert" : ""}" data-k="${k}"
        aria-selected="${k === waitTab}">${esc(title)}<span class="n">${bucket[k].length}</span></button>`).join("")}</div>`);
    const pane = el('<div class="sub-pane" role="tabpanel"></div>');
    const [, , note] = GROUPS.find(([k]) => k === waitTab);
    if (bucket[waitTab].length) {
      if (note) pane.appendChild(el(`<p class="muted sub-note">${esc(note)}</p>`));
      bucket[waitTab].forEach((n) => pane.appendChild(n));
    } else pane.appendChild(el(`<p class="muted">${esc(EMPTY[waitTab])}</p>`));
    bar.querySelectorAll(".sub-tab").forEach((b) => b.addEventListener("click", () => { waitTab = b.dataset.k; waitTabPicked = true; drawWaits(); }));
    box.appendChild(bar); box.appendChild(pane);
    syncAlert(bucket.answer.length);
  }
  // '참여만 할래요' 뒤: 안내 + 10초 뒤 처음 화면으로 (멈출 수 있음)
  function joinedCard(text, canHost, waitId) {
    const card = el(`<div class="card joined"><p class="kicker">참여 대기</p><div class="prose">${md(text)}</div>
      ${canHost ? `<p class="nudge"><span class="ms" aria-hidden="true">campaign</span>함께할 분들은 이미 모였어요. <b>지금 열면 바로 모임이 시작돼요.</b>
        <button type="button" class="btn-secondary small to-host">내가 모임 열기</button></p>` : ""}
      <p class="muted">위쪽 <b>내 모임</b> 탭에서 확인하거나 취소할 수 있어요.</p>
      <p class="muted"><span class="count-down">10</span>초 뒤 처음 화면으로 돌아가요.</p>
      <div class="btn-row"><button type="button" class="btn-primary now">지금 이동</button><button type="button" class="ghost stay">이 화면에 머물기</button>
      <button type="button" class="ghost mine">내 모임 보기</button></div></div>`);
    let left = 10;
    const cd = card.querySelector(".count-down");
    const timer = setInterval(() => {
      left -= 1; cd.textContent = String(left);
      if (left <= 0) { clearInterval(timer); if (!busy && document.body.contains(card)) goHome(); }
    }, 1000);
    const stop = (msg) => { clearInterval(timer); card.querySelector(".count-down").parentElement.textContent = msg; };
    card.querySelector(".now").addEventListener("click", () => { clearInterval(timer); goHome(); });
    card.querySelector(".stay").addEventListener("click", () => stop("이 화면에 머물러요."));
    card.querySelector(".mine").addEventListener("click", () => { stop("이 화면에 머물러요."); setView("wait"); });
    const th = card.querySelector(".to-host");
    if (th) th.addEventListener("click", () => {   // 역할 바꾸기: 대기에서 빼고 모임장 카드로
      stop("모임을 여는 중이에요."); th.disabled = true;
      storeWaits(myWaits().filter((w) => w.id !== waitId));
      send("모임장으로 열래요");
    });
    return card;
  }
  async function loadIdeas() {
    ideaRegion = region;
    try {
      const j = await (await fetch("/api/ideas?region=" + encodeURIComponent(region))).json();
      // 내 관심사와 겹치는 카드를 앞쪽에 (나머지는 서버가 섞은 순서 그대로)
      ideas = (j.items || []).map((a, i) => [a, i]).sort((x, y) => (likes(y[0]) - likes(x[0])) || (x[1] - y[1])).map(([a]) => a);
      ideaAt = 0; drawDeck(); stage.focus();
    } catch { stage.innerHTML = '<p class="muted">활동을 불러오지 못했어요.</p>'; }
  }
  function ideaCard(it, cls) {
    return el(`<div class="swipe ${cls}"><span class="sw-stamp yes">찾기</span><span class="sw-stamp no">넘기기</span>
      <div class="sw-top">${/^img\/ideas\/[a-z-]+\.jpg$/.test(it.img || "") ? `<img src="${it.img}" alt="" draggable="false" width="960" height="560">` : `<span class="ms" aria-hidden="true">${esc(it.icon)}</span>`}</div>
      <div class="sw-body"><p class="sw-title">${esc(it.title)}</p><p class="sw-sub">${esc(it.sub)}</p>
      <div class="sw-meta">${likes(it) ? '<span class="sw-chip mine">내 관심사</span>' : ""}<span class="sw-chip">${esc(it.when)}</span>
        ${it.count > 0 ? `<span class="sw-chip hot">${esc(regionLabel(region))} 관심 ${esc(it.count)}명</span>` : `<span class="sw-chip">아직 관심 없음 · 첫 사람이 되어 보기</span>`}</div></div></div>`);
  }
  function drawDeck() {
    stage.innerHTML = "";
    if (!ideas.length) { stage.innerHTML = '<p class="muted">보여 줄 활동이 없어요.</p>'; return; }
    const cur = ideas[ideaAt % ideas.length], next = ideas[(ideaAt + 1) % ideas.length];
    if (ideas.length > 1) stage.appendChild(ideaCard(next, "back"));
    const front = ideaCard(cur, "front");
    stage.appendChild(front);
    $("#deck-count").textContent = `${(ideaAt % ideas.length) + 1} / ${ideas.length}`;
    drag(front);
  }
  // 진행 중인 모임 찾기가 있으면: 넘기기는 그대로, '이걸로 찾기'는 끝난 뒤에 (지금 대화를 덮어쓰지 않게)
  let armed = false;   // 이미 대화가 있을 때 '이걸로 찾기'를 한 번 더 넘기면 새 모임으로 시작
  function deckNote(html) { const n = $("#deck-note"); n.innerHTML = html; n.hidden = !html;
    const b = n.querySelector(".go-make"); if (b) b.addEventListener("click", () => setView(false)); }
  function decide(like) {
    const front = stage.querySelector(".swipe.front");
    if (!front) return;
    const it = ideas[ideaAt % ideas.length];
    if (like && busy) {
      front.style.transform = ""; front.querySelectorAll(".sw-stamp").forEach((x) => { x.style.opacity = "0"; });
      deckNote('지금 모임을 찾는 중이에요. 끝난 뒤에 이 활동으로 새로 찾을 수 있어요. <button type="button" class="go-make">진행 상황 보기</button>');
      return;
    }
    if (like && log.children.length && !armed) {
      armed = true;
      front.style.transform = ""; front.querySelectorAll(".sw-stamp").forEach((x) => { x.style.opacity = "0"; });
      deckNote(`지금 대화 대신 <b>${esc(it.title)}</b>(으)로 새 모임을 찾을까요? 한 번 더 오른쪽으로 넘기면 시작해요. <button type="button" class="go-make">지금 대화로 돌아가기</button>`);
      return;
    }
    armed = false; deckNote("");
    front.style.transform = `translateX(${like ? 140 : -140}%) rotate(${like ? 14 : -14}deg)`; front.style.opacity = "0";
    setTimeout(() => {
      if (like) { setView(false); goHome(); input.value = it.text; form.requestSubmit(); }
      else { ideaAt += 1; drawDeck(); }
    }, 200);
  }
  function drag(card) {
    let x0 = null, dx = 0;
    const yes = card.querySelector(".sw-stamp.yes"), no = card.querySelector(".sw-stamp.no");
    card.addEventListener("pointerdown", (e) => { x0 = e.clientX; dx = 0; card.classList.add("dragging"); card.setPointerCapture(e.pointerId); });
    card.addEventListener("pointermove", (e) => {
      if (x0 === null) return;
      dx = e.clientX - x0;
      card.style.transform = `translateX(${dx}px) rotate(${dx / 20}deg)`;
      yes.style.opacity = String(Math.max(0, Math.min(1, dx / 90))); no.style.opacity = String(Math.max(0, Math.min(1, -dx / 90)));
    });
    const end = () => {
      if (x0 === null) return;
      x0 = null; card.classList.remove("dragging");
      if (Math.abs(dx) > 90) decide(dx > 0);
      else { card.style.transform = ""; yes.style.opacity = "0"; no.style.opacity = "0"; }
    };
    card.addEventListener("pointerup", end); card.addEventListener("pointercancel", end);
  }
  $("#deck-skip").addEventListener("click", () => decide(false));
  $("#deck-like").addEventListener("click", () => decide(true));
  stage.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight") { e.preventDefault(); decide(true); }
    if (e.key === "ArrowLeft") { e.preventDefault(); decide(false); }
  });

  // 처음 화면으로: 진행 중이던 대화는 버리지 않고 잠시 보관한다 → 처음 화면의 '이어서 하기'로 돌아갈 수 있음
  let paused = null;
  function toast(msg) {
    const t = el(`<div class="toast" role="status">${esc(msg)}</div>`); document.body.appendChild(t); setTimeout(() => t.remove(), 2600);
  }
  // ── 참여 링크(?join=모임번호)로 들어온 경우: 바로 그 모임의 참여 신청 카드 ──
  async function openJoinLink() {
    const id = new URLSearchParams(location.search).get("join");
    if (!id) return;
    history.replaceState(null, "", location.pathname);   // 새로 고침해도 또 뜨지 않게
    let m;
    try { const r = await fetch("/api/meetings/" + encodeURIComponent(id)); if (!r.ok) throw new Error(); m = await r.json(); }
    catch { startMode(true); add(banner("warn", "모임을 찾을 수 없어요. 마감됐거나 시연 서버가 다시 시작됐을 수 있어요. 같은 관심사로 새로 찾아보세요.")); return; }
    startMode(true);
    const card = el(`<div class="card approve"><p class="kicker">모집글로 들어오셨어요</p><h3>${esc(m.title || "모임")}</h3>
      <div class="tags"><span class="fact">매주 ${esc(m.weekday)} ${esc(m.time)}${m.end ? "–" + esc(m.end) : ""}</span><span class="fact">${esc(m.place || "장소 확정 전")}</span>
        <span class="fact">지금 ${esc(m.count)}명 · 남은 자리 ${esc(m.seats_left)}명</span></div>
      <p class="muted">신청하면 모임을 연 분이 수락해야 확정돼요 (24시간 안에 답이 없으면 신청이 풀려요). 진행은 회차마다 돌아가며 해요.</p>
      <p class="err" hidden></p>
      ${myTurns(m.rotation)}
      <div class="btn-row"><button type="button" class="approve-btn go" ${m.seats_left && !m.mine && m.open !== false ? "" : "disabled"}>${m.mine ? "내가 연 모임이에요" : m.open === false ? "모집이 끝났어요" : m.seats_left ? "참여 신청" : "자리가 다 찼어요"}</button>
      <button type="button" class="ghost back">처음 화면으로</button></div></div>`);
    card.querySelector(".back").addEventListener("click", () => { log.innerHTML = ""; startMode(false); });
    card.querySelector(".go").addEventListener("click", async () => {
      const b = card.querySelector(".go"); b.disabled = true;
      try {
        const r = await (await fetch("/api/meetings/" + encodeURIComponent(id) + "/join", { method: "POST" })).json();
        if (r.ok) { saveWait({ ...r.meeting, kind: "meeting" }); b.textContent = r.already ? "이미 신청했어요" : "신청 보냄 · 모임장 수락 대기";
          add(el(`<div class="card"><p>참여 신청이 접수됐어요. 위쪽 <b>내 모임</b> 탭에서 확인·취소할 수 있어요.</p></div>`)); }
        else { const e = card.querySelector(".err"); e.textContent = r.reason === "full" ? "그 사이 자리가 다 찼어요." : r.reason === "own" ? "내가 연 모임에는 신청할 수 없어요." : ["blocked", "removed"].includes(r.reason) ? "이 모임에는 지금 참여 신청을 할 수 없어요." : "모임이 닫혔어요."; e.hidden = false; }
      } catch { b.disabled = false; }
    });
    add(card);
  }
  openJoinLink();

  function goHome() {
    if (busy) { toast("지금 찾는 중이에요. 끝난 뒤에 이동할 수 있어요."); return; }
    if (!$("#browse").hidden || !$("#waitview").hidden) setView(false);
    if (log.children.length && sessionId) {   // 대화 보관
      const frag = document.createDocumentFragment(); while (log.firstChild) frag.appendChild(log.firstChild);
      paused = { frag, sessionId, lastPhase, lastKit, kitEdit, chatLink, fbShown, calHref: $("#cal-badge").href,
        steps: steps.map((li) => ["run", "done", "wait"].find((c) => li.classList.contains(c)) || "") };
    }
    startMode(false); sessionId = null; lastPhase = null; lastKit = ""; kitEdit = { plan: "", recruit: "" }; chatLink = ""; rouletteShown = false; joinLink = ""; fbShown = false; log.innerHTML = "";
    $("#cal-badge").href = CAL_HOME; resetSteps(); window.scrollTo(0, 0); input.focus();
    $("#resume").hidden = !paused;
    if (prefsPending) { prefsPending = false; applyPrefs(); }
  }
  function resumeChat() {
    if (!paused || busy) return;
    const p = paused; paused = null; $("#resume").hidden = true;
    log.innerHTML = ""; log.appendChild(p.frag);
    ({ sessionId, lastPhase, lastKit, kitEdit, chatLink, fbShown } = p);
    $("#cal-badge").href = p.calHref; startMode(true);
    p.steps.forEach((st, i) => setStep(i, st));
    const last = log.lastElementChild; if (last) last.scrollIntoView({ block: "end" });
  }
  $("#resume-go").addEventListener("click", () => { if (!$("#browse").hidden || !$("#waitview").hidden) setView(false); resumeChat(); });
  $("#resume-drop").addEventListener("click", () => { paused = null; $("#resume").hidden = true; });
  $("#home").addEventListener("click", (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1) return;   // 새 탭으로 열기는 그대로
    e.preventDefault(); if (!busy) goHome();
  });
})();
