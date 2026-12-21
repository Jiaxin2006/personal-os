"use strict";

const view = document.querySelector("#view");
const tabs = document.querySelector("#tabs");
const connection = document.querySelector("#connection");
const notice = document.querySelector("#notice");
let token = localStorage.getItem("personal-os-pairing") || "";
let snapshot, week, page = "timer", readAt = 0, busy = false, dirty = false, reading = false;
let noticeTimer, renderedData;
const pages = {timer: "计时", overview: "总览", activity: "记录", review: "复盘", settings: "设置"};
const pairingCode = new URLSearchParams(location.hash.slice(1)).get("pair");
if (pairingCode) {
  history.replaceState(null, "", location.pathname);
  token = pairingCode;
  localStorage.setItem("personal-os-pairing", token);
}

function el(tag, attributes, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes || {})) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "value") node.value = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter(child => child != null));
  return node;
}
const named = (name, control) => el("label", {}, name, control);
const card = (...items) => el("section", {class: "card"}, ...items);
const row = (...items) => el("div", {class: "row"}, ...items);
const actions = (...items) => el("div", {class: "actions"}, ...items);
const button = (name, onclick, style, disabled) => el("button", {type: "button", onclick, class: style, disabled}, name);
const heading = text => el("h2", {}, text);

async function api(payload) {
  const response = await fetch("/api", {
    method: "POST",
    headers: {"Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept-Language": "zh-Hans"},
    body: JSON.stringify({...payload, device_timezone: Intl.DateTimeFormat().resolvedOptions().timeZone}),
    signal: AbortSignal.timeout(28000),
    cache: "no-store"
  });
  if (response.status === 401) {
    disconnect();
    throw new Error("配对码已失效，请重新配对。");
  }
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || "操作未完成，请重试。");
    error.code = data.code;
    throw error;
  }
  return data;
}

function notify(message) {
  notice.textContent = message;
  notice.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { notice.hidden = true; }, 4500);
}

async function refresh({silent = false, force = false} = {}) {
  if (!token || reading) return;
  reading = true;
  const requestedWeek = week;
  try {
    const next = await api({action: "snapshot", week_start: requestedWeek});
    if (requestedWeek !== week) return;
    snapshot = next;
    readAt = performance.now();
    connection.textContent = next.workspace_kind === "hosted" ? "服务器已连接" : "Mac 已连接";
    const editing = view.contains(document.activeElement) && document.activeElement.matches("input, textarea, select");
    if (force || renderedData !== displayedData() && !dirty && !editing) render();
    else updateTimer();
    checkMobileCelebrations();
  } catch (error) {
    connection.textContent = token ? "连接中断" : "";
    if (!silent) notify(error.message);
  } finally {
    reading = false;
  }
}

function displayedData() {
  if (!snapshot) return undefined;
  const {profile, timer, week_start, statistics, activities, trends, tasks, reviews} = snapshot;
  const status = [timer.mode, timer.category];
  switch (page) {
    case "timer": return JSON.stringify([profile.revision, status]);
    case "overview": return JSON.stringify([week_start, {...statistics, preview_seconds: 0}, trends]);
    case "activity": return JSON.stringify([week_start, snapshot.today, profile.revision, status,
      activities.filter(item => item.saved)]);
    case "review": return JSON.stringify([week_start, tasks, reviews.find(item => item.week_start === week_start)]);
    default: return JSON.stringify([profile.revision, snapshot.effective_timezone]);
  }
}

async function write(payload, message = "已同步", changesWeek = false) {
  if (busy || !token) return;
  busy = true;
  try {
    await api(payload);
    dirty = false;
    if (changesWeek) week = undefined;
    if (reading) {
      // A read already in flight may contain data from before this write.
      while (reading) await new Promise(resolve => setTimeout(resolve, 40));
    }
    await refresh({force: true});
    notify(message);
  } catch (error) {
    if (error.code === "overlap_conflict" && !payload.allow_overlap &&
        confirm(error.message + "\n\n是否仍要强制保存（不会覆盖已有记录）？")) {
      busy = false;
      return write({...payload, allow_overlap: true}, message, changesWeek);
    }
    notify(error.message);
  } finally {
    busy = false;
  }
}

function disconnect() {
  localStorage.removeItem("personal-os-pairing");
  token = "";
  snapshot = undefined;
  week = undefined;
  dirty = false;
  connection.textContent = "";
  render();
}
function pairing() {
  const input = el("input", {autocomplete: "off", autocapitalize: "none", spellcheck: "false",
                             type: "password", required: true});
  const submit = el("button", {class: "primary", type: "submit"}, "连接");
  return card(
    heading("连接你的 Mac"),
    el("p", {}, "在 Mac 上打开 Personal OS → 设置 → 手机访问，复制配对码。"),
    el("form", {onsubmit: async event => {
      event.preventDefault();
      const entered = input.value.trim();
      token = entered;
      submit.disabled = true;
      await refresh({force: true});
      if (snapshot && token === entered) localStorage.setItem("personal-os-pairing", token);
      else token = "";
      submit.disabled = false;
    }}, named("应用配对码", input), submit)
  );
}
function go(next) {
  if (next === page) return;
  if (next !== page && dirty && !confirm("放弃当前未保存的修改？")) return;
  page = next;
  dirty = false;
  render();
  view.focus({preventScroll: true});
  window.scrollTo(0, 0);
}
function render() {
  renderedData = displayedData();
  tabs.hidden = !snapshot;
  tabs.replaceChildren(...Object.entries(pages).map(([id, label]) =>
    el("button", {type: "button", "aria-current": page === id ? "page" : null, onclick: () => go(id)}, label)));
  if (!snapshot) {
    view.replaceChildren(token && !view.childElementCount
      ? card(heading("正在连接 Mac"), button("重试", () => refresh({force: true})), button("重新配对", disconnect))
      : pairing());
    return;
  }
  const contents = {timer, overview, activity, review, settings};
  view.replaceChildren(el("div", {class: "stack"}, el("h1", {}, pages[page]), contents[page]()));
  updateTimer();
}

function timeText(seconds) {
  const value = Math.max(0, Math.floor(seconds));
  return [Math.floor(value / 3600), Math.floor(value / 60) % 60, value % 60]
    .map(part => String(part).padStart(2, "0")).join(":");
}
function duration(seconds) {
  const minutes = Math.floor(seconds / 60);
  return minutes > 59 ? Math.floor(minutes / 60) + " 小时 " + minutes % 60 + " 分" :
    minutes ? minutes + " 分" : Math.floor(seconds) + " 秒";
}
function categoryName(id) {
  return snapshot.profile.categories.find(item => item.id === id)?.name || id;
}
function categoryPicker(selected) {
  const select = el("select", {required: true}, snapshot.profile.categories.filter(item => !item.archived)
    .map(item => el("option", {value: item.id, selected: selected === item.id}, item.name)));
  return select;
}
function timerCommand(command, category) {
  return write({action: "timer", command, ...(category ? {category} : {})});
}
function timer() {
  const state = snapshot.timer;
  const picker = categoryPicker(state.category);
  const controls = state.active ? actions(
    button(state.running ? "暂停" : "继续", () => timerCommand(state.running ? "pause" : "resume")),
    button("保存并结束", () => timerCommand("stop"), "primary")
  ) : button("开始计时", () => timerCommand("start", picker.value), "primary", !picker.options.length);
  return [
    el("section", {class: "card timer"}, el("p", {}, state.active ?
      categoryName(state.category) + (state.running ? " · 计时中" : " · 已暂停") : "准备开始"),
      el("output", {id: "elapsed", "aria-label": "计时时长"}, "00:00:00"), controls,
      named(state.active ? "切换类别" : "活动类别", picker),
      state.active && actions(button("保存并切换", () => timerCommand("switch", picker.value), null, !picker.options.length),
        button("丢弃本次", () => { if (confirm("丢弃本次计时？")) timerCommand("discard"); }, "danger"))),
    card(button("恢复上次丢弃的计时", () => timerCommand("restore")))
  ];
}
function updateTimer() {
  const display = document.querySelector("#elapsed");
  if (!display || !snapshot) return;
  const state = snapshot.timer;
  display.textContent = timeText(state.elapsed_seconds + (state.running ? (performance.now() - readAt) / 1000 : 0));
}
function weekPicker() {
  const {week_start, week_end} = snapshot;
  const change = offset => {
    if (dirty && !confirm("放弃当前未保存的修改？")) return;
    if (reading) return;
    dirty = false;
    if (!offset) week = undefined;
    else {
      const date = new Date(week_start + "T00:00:00Z");
      date.setUTCDate(date.getUTCDate() + offset);
      week = date.toISOString().slice(0, 10);
    }
    refresh({force: true});
  };
  return el("div", {class: "week"},
    el("button", {type: "button", "aria-label": "上一周", onclick: () => change(-7)}, "‹"),
    el("span", {}, week_start + " — " + week_end),
    el("button", {type: "button", "aria-label": "下一周", onclick: () => change(7)}, "›"),
    button("本周", () => change(0)));
}
function workPeriodLabel(id) {
  return {morning: "上午", afternoon: "下午", evening: "晚上", night: "凌晨"}[id] || id;
}
function hourlyWorkCard(stats) {
  const timed = stats.timed_work_seconds || 0;
  const untimed = stats.untimed_work_seconds || 0;
  const periods = stats.work_periods || [];
  const hourly = stats.hourly_work || [];
  if (!timed) {
    return card(heading("工作时段分布"), el("p", {}, "这一周还没有带起始时间的工作记录。"),
      untimed ? el("small", {}, "另有 " + duration(untimed) + " 工作投入未记录起始时间。") : null);
  }
  const top = [...periods].sort((a, b) => b.seconds - a.seconds)[0];
  const maxHour = Math.max(1, ...hourly.map(item => item.seconds));
  const rangeText = item => String(item.start_hour).padStart(2, "0") + ":00–" + String(item.end_hour).padStart(2, "0") + ":00";
  return card(heading("工作时段分布"),
    top && top.seconds > 0 ? el("p", {}, "主要集中在" + workPeriodLabel(top.id) + "（" + rangeText(top) + "），占 " + Math.round(top.share * 100) + "%。") : null,
    el("div", {class: "hours-chart", role: "img", "aria-label": "24小时工作时段分布"},
      hourly.map(item => {
        const pct = item.seconds > 0 ? Math.max(6, Math.round((item.seconds / maxHour) * 100)) : 0;
        const label = String(item.hour).padStart(2, "0") + ":00–" + String(item.hour + 1).padStart(2, "0") + ":00 " + duration(item.seconds);
        return el("span", {class: "hour-bar", title: label},
          el("i", {style: "height:" + pct + "%"}));
      })),
    el("div", {class: "hours-axis"}, ["00", "06", "12", "18", "23"].map(mark => el("small", {}, mark + ":00"))),
    el("div", {class: "list"}, periods.map(item =>
      row(el("div", {}, workPeriodLabel(item.id) + " ", el("small", {}, rangeText(item))),
        el("span", {}, duration(item.seconds) + (item.seconds > 0 ? " · " + Math.round(item.share * 100) + "%" : ""))))),
    untimed ? el("small", {}, "另有 " + duration(untimed) + " 工作投入未记录起始时间，未计入时段分布。") : null);
}
function isCelebratableGoal(goal) {
  return goal && goal.status === "met" && goal.actual > 0 &&
    (goal.kind === "minimum_duration" || goal.kind === "frequency" || goal.kind === "duration_range");
}
function goalTier(goal) {
  const profileGoal = snapshot?.profile?.goals?.find(item => item.id === goal.id);
  const countsAsWork = Boolean(profileGoal?.filter?.counts_as_work);
  if (goal.id === "total-work-weekly" || (goal.kind === "minimum_duration" && countsAsWork)) return "fireworks";
  if (goal.kind === "frequency") return "constellation";
  if (goal.kind === "duration_range") return "harmony";
  return "petals";
}
function goalBadgeText(goal) {
  if (goal.status === "met") {
    if (goal.kind === "maximum_duration") return "当前未超限";
    if (goal.kind === "duration_range") return "恰在目标区间";
    if (goal.unit === "days") {
      const extra = Math.max(0, Math.floor(goal.actual - goal.target));
      return extra > 0 ? "已达标 · 超额 " + extra + " 天" : "本周已达标";
    }
    const over = goal.actual - goal.target;
    return over >= 60 ? "已达标 · 超额 " + duration(over) : "本周已达标";
  }
  return {below: "尚有差距", over: "超出范围", observing: "仅观察"}[goal.status] || "";
}
function workMetricDetail(goal) {
  if (!goal) return "本周已保存";
  const remaining = goal.target - goal.actual;
  const over = goal.actual - goal.target;
  if (goal.status === "met" || remaining <= 0) {
    return over >= 60 ? "已达标 · 超额 " + duration(over) : "本周目标已达成";
  }
  if (remaining < 60) return "距目标不到 1 分钟";
  return "还差 " + duration(remaining);
}

const CELEBRATED_KEY = "personal-os-celebrated-goals-v1";
let activeCelebrationFrame = 0;
function celebratedSet() {
  try { return new Set(JSON.parse(localStorage.getItem(CELEBRATED_KEY) || "[]")); }
  catch { return new Set(); }
}
function saveCelebrated(set) {
  try { localStorage.setItem(CELEBRATED_KEY, JSON.stringify(Array.from(set).slice(-200))); }
  catch {}
}
function stopCelebration() {
  if (activeCelebrationFrame) cancelAnimationFrame(activeCelebrationFrame);
  activeCelebrationFrame = 0;
  document.querySelector("#celebration-layer")?.remove();
}
function playCelebration(goal) {
  if (!isCelebratableGoal(goal)) return;
  stopCelebration();
  const tier = goalTier(goal);
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
  const over = goal.actual - goal.target;
  const headline = tier === "fireworks" ? "本周总工作投入已达成"
    : tier === "harmony" ? "「" + goal.name + "」恰在目标区间"
    : "「" + goal.name + "」已达标";
  const subtitle = tier === "fireworks"
    ? (over >= 60 ? "已超额 " + duration(over) + "，每一段专注都算数。" : "踏实走完这一周，给努力放一场烟花。")
    : tier === "constellation" ? "连日积累，自有回响。"
    : tier === "harmony" ? "张弛有度，节奏正好。"
    : "深度投入，恰逢其时。";

  const layer = el("div", {id: "celebration-layer", class: "celebration-layer"});
  const banner = el("button", {type: "button", class: "celebration-banner", onclick: stopCelebration},
    el("strong", {}, headline), el("small", {}, subtitle));
  layer.append(banner);

  if (!reduced) {
    const canvas = el("canvas", {class: "celebration-canvas"});
    layer.prepend(canvas);
    document.body.append(layer);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const resize = () => {
      canvas.width = Math.floor(window.innerWidth * dpr);
      canvas.height = Math.floor(window.innerHeight * dpr);
    };
    resize();
    const ctx = canvas.getContext("2d");
    const totalMs = tier === "fireworks" ? 4200 : 3000;
    const start = performance.now();
    const palette = ["#e0a83b", "#5c57d4", "#d95b5b", "#3e8e6e", "#f6eedb"];
    const shells = [
      {t: 0, sx: 0.25, ax: 0.24, ay: 0.34, c: palette[0]},
      {t: 320, sx: 0.74, ax: 0.76, ay: 0.30, c: palette[1]},
      {t: 680, sx: 0.50, ax: 0.50, ay: 0.24, c: palette[0]},
      {t: 1180, sx: 0.34, ax: 0.32, ay: 0.40, c: palette[3]},
      {t: 1580, sx: 0.66, ax: 0.68, ay: 0.36, c: palette[2]},
    ];
    const tick = now => {
      const elapsed = now - start;
      if (elapsed >= totalMs || !layer.isConnected) { stopCelebration(); return; }
      const w = canvas.width / dpr, h = canvas.height / dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const fadeOut = Math.min(1, Math.max(0, (totalMs - elapsed) / 700));
      if (tier === "fireworks") {
        ctx.fillStyle = "rgba(18, 16, 26, " + (0.14 * fadeOut) + ")";
        ctx.fillRect(0, 0, w, h);
        const minDim = Math.min(w, h);
        for (const s of shells) {
          const local = elapsed - s.t;
          if (local < 0) continue;
          const sx = w * s.sx, sy = h * 1.02, ax = w * s.ax, ay = h * s.ay;
          if (local < 500) {
            const p = local / 500, ease = 1 - Math.pow(1 - p, 2.2);
            ctx.fillStyle = s.c;
            ctx.globalAlpha = 0.85 * fadeOut;
            ctx.beginPath();
            ctx.arc(sx + (ax - sx) * p, sy + (ay - sy) * ease, 2.8, 0, Math.PI * 2);
            ctx.fill();
          } else {
            const dt = (local - 500) / 1000;
            if (dt > 1.8) continue;
            const alpha = Math.pow(Math.max(0, 1 - dt / 1.8), 1.4) * fadeOut;
            const decay = (1 - Math.exp(-1.6 * dt)) / 1.6;
            const g = minDim * 0.24;
            for (let i = 0; i < 36; i++) {
              const ang = (i / 36) * Math.PI * 2;
              const spd = minDim * (0.24 + ((i * 37) % 17) * 0.012);
              const px = ax + Math.cos(ang) * spd * decay;
              const py = ay + Math.sin(ang) * spd * decay + 0.5 * g * dt * dt;
              ctx.fillStyle = i % 4 === 0 ? palette[4] : s.c;
              ctx.globalAlpha = alpha;
              ctx.beginPath();
              ctx.arc(px, py, 2.2, 0, Math.PI * 2);
              ctx.fill();
            }
          }
        }
      } else if (tier === "constellation") {
        const t = elapsed / 1000;
        const pts = Array.from({length: 6}, (_, i) => {
          const u = i / 5;
          return [w * (0.18 + 0.64 * u), h * (0.34 - 0.08 * Math.sin(u * Math.PI))];
        });
        ctx.strokeStyle = palette[0];
        ctx.lineWidth = 1.5;
        ctx.globalAlpha = 0.55 * fadeOut;
        ctx.beginPath();
        pts.forEach(([x, y], i) => {
          if (t < i * 0.14) return;
          if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        });
        ctx.stroke();
        pts.forEach(([x, y], i) => {
          if (t < i * 0.14) return;
          ctx.fillStyle = i % 2 === 0 ? palette[0] : palette[3];
          ctx.globalAlpha = 0.9 * fadeOut;
          ctx.beginPath(); ctx.arc(x, y, 3.6, 0, Math.PI * 2); ctx.fill();
        });
      } else if (tier === "harmony") {
        const t = elapsed / 1000;
        const cx = w * 0.5, cy = h * 0.34, maxR = Math.min(w, h) * 0.28;
        for (let r = 0; r < 3; r++) {
          const lt = t - r * 0.24;
          if (lt <= 0) continue;
          const p = Math.min(1, lt / 1.8);
          ctx.strokeStyle = r % 2 === 0 ? palette[3] : palette[0];
          ctx.lineWidth = 2;
          ctx.globalAlpha = (1 - p * 0.75) * 0.55 * fadeOut;
          ctx.beginPath(); ctx.arc(cx, cy, maxR * (0.2 + 0.8 * p), 0, Math.PI * 2); ctx.stroke();
        }
      } else {
        const t = elapsed / 1000;
        for (let i = 0; i < 28; i++) {
          const lt = t - (i % 7) * 0.1;
          if (lt <= 0) continue;
          const x = w * (0.12 + ((i * 29) % 76) / 100) + Math.sin(lt * 2.1 + i) * 20;
          const y = h * 0.12 + lt * (65 + (i % 5) * 14);
          ctx.fillStyle = i % 4 === 0 ? palette[0] : palette[1];
          ctx.globalAlpha = 0.78 * fadeOut;
          ctx.beginPath(); ctx.ellipse(x, y, 5, 3, lt + i, 0, Math.PI * 2); ctx.fill();
        }
      }
      ctx.globalAlpha = 1;
      activeCelebrationFrame = requestAnimationFrame(tick);
    };
    activeCelebrationFrame = requestAnimationFrame(tick);
  } else {
    document.body.append(layer);
    setTimeout(() => { if (layer.isConnected) stopCelebration(); }, 3000);
  }
}
function checkMobileCelebrations() {
  if (!snapshot) return;
  const {week_start, week_end, today, statistics} = snapshot;
  if (!week_start || !week_end || !(week_start <= today && today <= week_end)) return;
  const eligible = (statistics?.goals || []).filter(isCelebratableGoal);
  if (!eligible.length) return;
  const seen = celebratedSet();
  const fresh = eligible.filter(goal => !seen.has(week_start + "|" + goal.id));
  if (!fresh.length) return;
  fresh.forEach(goal => seen.add(week_start + "|" + goal.id));
  saveCelebrated(seen);
  const rank = {harmony: 1, petals: 2, constellation: 3, fireworks: 4};
  fresh.sort((a, b) => rank[goalTier(b)] - rank[goalTier(a)]);
  playCelebration(fresh[0]);
}

function overview() {
  const stats = snapshot.statistics;
  const workGoal = stats.goals.find(item => item.id === "total-work-weekly");
  const metrics = [
    ["总投入", duration(stats.total_seconds), null],
    ["工作投入", duration(stats.work_seconds), workMetricDetail(workGoal)],
    ["科研天数", stats.research_days + " 天", null]
  ];
  return [weekPicker(), card(el("div", {class: "metrics"}, metrics.map(([name, value, detail]) =>
    el("div", {class: "metric"}, el("small", {}, name), el("strong", {}, value),
      detail ? el("small", {class: workGoal?.status === "met" ? "met-note" : null}, detail) : null)))),
    card(heading("每周目标"), stats.goals.map(goal => {
      const unit = goal.unit === "days" ? value => value + " 天" : duration;
      const badge = goalBadgeText(goal);
      const statusEl = isCelebratableGoal(goal)
        ? el("button", {type: "button", class: "goal-badge met", title: "点击重放达成庆祝动效",
            onclick: () => playCelebration(goal)}, "✦ " + badge)
        : el("small", {}, badge);
      return el("div", {class: "stack"}, row(goal.name, statusEl),
        row(el("small", {}, unit(goal.actual)), el("small", {},
          goal.minimum != null && goal.maximum != null ? unit(goal.minimum) + "–" + unit(goal.maximum) :
            goal.target ? (goal.maximum != null ? "≤ " : "≥ ") + unit(goal.target) : "")),
        goal.target ? el("progress", {value: goal.progress, max: 1, "aria-label": goal.name}) : null);
    })),
    hourlyWorkCard(stats),
    el("section", {class: "card list"}, heading("按天统计"), stats.days.map(day => row(day.day, duration(day.seconds)))),
    el("section", {class: "card list"}, heading("按类别统计"), stats.category_totals.map(item => row(item.name, duration(item.seconds)))),
    el("section", {class: "card list"}, heading("近四周工作投入"), snapshot.trends.map(item => row(item.week_start, duration(item.work_seconds))))];
}
function activity() {
  const date = el("input", {type: "date", value: snapshot.today, required: true});
  const startTime = el("input", {type: "time"});
  const minutes = el("input", {type: "number", inputmode: "decimal", min: "0.01", max: "1440", step: "any", required: true});
  const picker = categoryPicker();
  const goals = el("select", {multiple: true}, snapshot.profile.goals.filter(item => !item.archived)
    .map(item => el("option", {value: item.id}, item.name)));
  const form = el("form", {oninput: markDirty, onsubmit: event => {
    event.preventDefault();
    const seconds = Math.round(Number(minutes.value) * 60);
    const payload = {action: "add_activity", day: date.value, category: picker.value, seconds,
      goal_ids: Array.from(goals.selectedOptions, option => option.value)};
    if (startTime.value) payload.start_time = startTime.value.slice(0, 5);
    write(payload, "补记已保存");
  }}, named("日期", date), named("起始时间（可选）", startTime), named("类别", picker), named("分钟", minutes),
  el("details", {}, el("summary", {}, "关联目标"), named("可选，可多选", goals)),
  el("button", {class: "primary", disabled: !picker.options.length}, "保存补记"));
  return [weekPicker(), card(heading("补记时间"), form),
    el("section", {class: "card list"}, heading("该周记录"),
      snapshot.activities.length ? snapshot.activities.map(item =>
        row(el("div", {}, categoryName(item.category), el("br"), el("small", {},
          [item.day, item.start_time && item.end_time ? item.start_time + "–" + item.end_time : item.logged_time,
            item.source === "manual" ? "补记" : null,
            item.saved ? null : "计时中"].filter(Boolean).join(" · "))),
        el("span", {}, duration(item.seconds)),
        item.saved && !item.id.startsWith("legacy:") ? button("删除", () => {
          if (confirm("删除这条时间记录？")) write({action: "delete_activity", id: item.id}, "记录已删除");
        }, "danger") : null)) : el("p", {}, "该周暂无记录。"))];
}
function markDirty() { dirty = true; }
function review() {
  const weekStart = snapshot.week_start;
  const saved = snapshot.reviews.find(item => item.week_start === weekStart);
  const original = saved?.text || "";
  const match = /^【科研进展】([^\r\n]+)\n\n/.exec(original);
  const research = el("input", {type: "text", oninput: markDirty, placeholder: "弄清了什么、排除了什么，或卡在哪里？"});
  research.value = match?.[1] || "";
  const input = el("textarea", {rows: 6, oninput: markDirty}, original.slice(match?.[0].length || 0));
  const reviewText = () => (research.value ? "【科研进展】" + research.value + "\n\n" : "") + input.value;
  const save = completed => write({action: "save_review", week_start: weekStart, text: reviewText(), completed});
  const status = {pending: "待完成", completed: "已完成", skipped: "已跳过"};
  const taskCard = task => {
    const text = el("textarea", {oninput: markDirty}, task.review_text || "");
    const set = status => write({action: "complete_task", id: task.id, text: text.value, status});
    return el("details", {class: "card"}, el("summary", {}, task.name + " · " + (task.is_overdue ? "已逾期" : status[task.status])),
      el("p", {}, task.due_on + " · " + task.description), named("任务笔记", text),
      actions(button(task.status === "completed" ? "保存修改" : "完成", () => set("completed"), "primary"),
        button("跳过", () => set("skipped")), button("保存为待完成", () => set("pending"))));
  };
  return [weekPicker(), card(row(heading("周复盘"), el("small", {}, saved?.completed ? "已完成" : "草稿")),
    named("本周科研进展（选填）", research), named("复盘笔记", input), actions(
      button(saved?.completed ? "重新打开" : "保存草稿", () => save(false)),
      button(saved?.completed ? "保存修改" : "完成复盘", () => save(true), "primary")),
    saved ? el("p", {}, "复盘快照 · 工作投入 " + duration(saved.statistics.work_seconds)) : null),
    heading("周期任务"), ...snapshot.tasks.filter(task => task.is_visible).map(taskCard)];
}
function settings() {
  const profile = snapshot.profile;
  const followsDevice = profile.follow_device_timezone === true;
  const timezone = snapshot.effective_timezone || profile.timezone;
  const editor = el("textarea", {class: "code", spellcheck: "false", oninput: markDirty},
    JSON.stringify(profile, null, 2));
  return [card(heading("同步设置"), el("p", {}, profile.name),
    el("p", {}, (followsDevice ? "跟随设备 · " : "固定时区 · ") + timezone),
    button(followsDevice ? "使用固定时区" : "跟随设备时区", () => {
      if (dirty && !confirm("放弃当前未保存的修改？")) return;
      write({action: "save_profile", profile: {...profile, follow_device_timezone: !followsDevice}}, "时区设置已同步");
    }),
    el("p", {}, "类别、目标和周期任务与 Mac 共用配置。也可以在这里修改完整配置。"),
    el("details", {}, el("summary", {}, "编辑配置 JSON"), named("个人配置", editor),
      button("保存配置", () => {
        try {
          const proposed = JSON.parse(editor.value);
          write({action: "save_profile", profile: proposed}, "配置已同步", true);
        } catch {
          notify("配置需为有效的 JSON。");
        }
      }, "primary"))),
    card(heading("安装和锁屏计时"),
      el("p", {}, "Safari → 分享 → 添加到主屏幕 → 作为网页 App 打开。"),
      el("details", {}, el("summary", {}, "设置计时快捷指令"),
        el("p", {}, "在快捷指令中添加「获取 URL 内容」，使用下面的地址，方法选 POST，请求体选 JSON。"),
        el("code", {}, location.origin + "/api/timer"),
        el("p", {}, "添加请求头 Authorization，值为 Bearer 加一个空格，再粘贴 Mac 上的快捷指令配对码。"),
        el("p", {}, "添加文本字段 command，值填 toggle。首次运行后，在系统设置把它分配给操作按钮或锁屏快捷指令控件。"))),
    card(button("解除此手机配对", disconnect, "danger"))];
}

render();
refresh({force: true});
setInterval(() => { if (!document.hidden && !busy) refresh({silent: true}); }, 8000);
setInterval(updateTimer, 1000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !busy) refresh({silent: true});
});
