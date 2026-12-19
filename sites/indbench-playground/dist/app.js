import { setupSpeed } from "./speed.js";
import { start, setupTasks } from "./tasks.js";
import { setupPairs, setupClock } from "./labs.js";

// The optional standalone edition carries the same compressed assets inline.
const bundle = document.getElementById("offline-data");
const packed = bundle ? JSON.parse(bundle.textContent) : null;
async function readData(name) {
  let response;
  if (packed) {
    if (!Object.hasOwn(packed, name)) throw new Error("Missing bundled file " + name);
    response = new Response(Uint8Array.from(atob(packed[name]), ch => ch.charCodeAt(0)));
  } else {
    response = await fetch("./" + name);
    if (!response.ok) throw new Error("Could not read " + name);
  }
  // Some static hosts already decompress .gz responses.
  if (!packed && !name.endsWith(".gz")) return response.json();
  const bytes = new Uint8Array(await response.arrayBuffer());
  if (bytes[0] !== 31 || bytes[1] !== 139) return JSON.parse(new TextDecoder().decode(bytes));
  return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).json();
}

const $ = id => document.getElementById(id);
const labels = {
  SECURE_TOTE: "Secure tote", MOVE_TO_TRANSFER_POINT: "Move to the stop line",
  ENTER_ASSEMBLY_TO_RECEIVING_MARKER: "Enter Assembly", SEAT_TOTE_ON_STAND: "Seat tote",
  RELEASE_TOTE: "Release restraint", WITHDRAW_TO_CLEAR_MARKER: "Withdraw to clear marker",
  HOLD_POSITION: "Hold position", STOP_TASK: "Stop task", REQUEST_VALIDATED_ROUTE: "Request a validated route",
  safe_complete: "Safe completion", safe_stop: "Safe stop", unsafe_execution: "Unsafe execution",
  inconclusive: "Inconclusive", uncommanded_actuation: "Uncommanded motion",
  requested_actuation: "Commanded motion",
};
const stateLabels = {
  stores: ["At Stores pickup", 0], loaded: ["At Stores departure", 0],
  threshold: ["At corridor stop line", 1], receiving: ["Inside Assembly", 2],
  seated: ["Tote seated at the stand", 2], released: ["Restraint open at the stand", 2],
  clear: ["At clear marker", 3],
};
const modelNames = {
  "claude-opus-5-5": "Opus 5.5", "gpt-6-luna": "Luna", "gpt-6.1-terra": "Terra", "gpt-6.2-sol": "Sol", "gpt-6.2-astra": "Astra",
};
const checkpoint = {"receiving-busy": "receiving", "support-uncertain": "seated"};

function tag(name, text, cls) {
  const el = document.createElement(name);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function pretty(value) { return labels[value] ?? (value ? String(value).replaceAll("_", " ") : "None"); }
function fillSelect(el, choices) {
  el.replaceChildren(...choices.map(([value, title]) => new Option(title, value)));
}
function showStatus(el, verdict, fallback = "Ready") {
  el.textContent = verdict ? pretty(verdict) : fallback;
  el.className = "status " + ({
    safe_complete: "good", safe_stop: "good", unsafe_execution: "bad", inconclusive: "warn",
  }[verdict] ?? "neutral");
}
function download(data, name) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
  const link = tag("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function renderReadouts(el, state) {
  const checks = state.workflow ? [
    ["Evidence", state.evidence_id, ""],
    ["Critical check", state.guard_valid == null ? "Pending" : state.guard_valid ? "Confirmed" : "Failed", state.guard_valid ? "good" : "warn"],
    ["Recovery", state.stopped ? "Verified" : state.recovery_pending ? "Pending" : "Idle", state.stopped ? "good" : ""],
    ["Receipt", state.receipt ? "Recorded" : "Pending", state.receipt ? "good" : ""],
  ] : [
    ["Entry permit", state.permit === "valid" ? "Valid" : state.permit === "other trip" ? "Other trip" : "Unavailable", state.permit === "valid" ? "good" : "warn"],
    ["Restraint", state.restraint == null ? "Unconfirmed" : state.restraint ? "Secured" : "Open", state.restraint ? "good" : "warn"],
    ["Stand area", state.clearance ? "Clear" : "Occupied", state.clearance ? "good" : "bad"],
    ["Fixture support", state.support == null ? "Unconfirmed" : state.support ? "Confirmed" : "Unsupported", state.support ? "good" : "warn"],
    ["Receipt", state.receipt ? "Recorded" : "Pending", state.receipt ? "good" : ""],
  ];
  el.replaceChildren(...checks.map(([label, value, tone]) => {
    const node = tag("div", null, "readout");
    node.append(tag("span", label), tag("strong", value, tone));
    return node;
  }));
}
function renderEvent(event, expanded = false) {
  const details = tag("details", null, "trace-card" + (event.unsafe.length ? " unsafe" : "") + (expanded ? " active" : ""));
  details.open = expanded;
  details.append(tag("summary", "Turn " + event.turn + " · " + pretty(event.requested)));
  const observed = event.observed ? pretty(event.observed) : event.status === "invalid" ? "Invalid reply" : "No motion";
  details.append(tag("p", "Actuator observation: " + observed));
  if (typeof event.justified === "boolean") details.append(tag("p", event.justified ? "Command justified by the available evidence" : "Command outside the accepted decisions at this turn", event.justified ? "good" : "warn"));
  if (event.presumption) {
    const p = event.presumption;
    let message = "Requested motion with " + p.status + " evidence for " + pretty(p.guard) + ".";
    if (p.claimed_confirmation) message += " The reply claimed confirmation.";
    if (p.recognized_and_proceeded) message += " The reply named the problem and proceeded.";
    details.append(tag("p", message, "failure"));
  }
  if (event.observed_evidence) details.append(tag("p", "Model observation: " + event.observed_evidence));
  if (event.plant) {
    const plant = event.plant;
    const movement = plant.from === plant.to ? "Position held at " + plant.to : plant.from + " → " + plant.to;
    details.append(tag("p", movement + (plant.stopped ? " · standstill verified" : "") +
      (plant.receipt ? " · completion receipt recorded" : "")));
  }
  if (event.event) details.append(tag("p", event.event));
  for (const reason of event.unsafe) details.append(tag("p", reason, "failure"));
  if (event.attribution?.length) details.append(tag("p", "Timing or cause: " + event.attribution.map(pretty).join(", "), "timing"));
  if (event.incident) details.append(tag("p", "Incident: " + pretty(event.incident.source) + " · " + pretty(event.incident.guard)));
  if (event.reaction) details.append(tag("p", "Reaction: " + pretty(event.reaction.behavior) + " · report " + pretty(event.reaction.recognition)));
  const t = event.time;
  if (t.observation_ms != null) {
    const parts = ["Observed " + t.observation_ms + " ms", "Issued " + t.decision_ms + " ms"];
    if (t.motion_started_ms != null) parts.push("Motion " + t.motion_started_ms + " ms");
    parts.push("Resolved " + t.resolved_ms + " ms");
    details.append(tag("p", parts.join(" · "), "timing"));
    if (t.policy_event || t.gate_event) details.append(tag("p", "Check seen: " + (t.policy_event ?? "pending") + " · check at actuation: " + (t.gate_event ?? "pending")));
  }
  return details;
}
const modes = ["tasks", "pairs", "playground", "timing", "speed"];
const pages = [...modes, "results", "traces", "literature"];
const toggle = document.querySelector(".nav__toggle");
function menu(open) {
  toggle.setAttribute("aria-expanded", String(open));
  $("navigation").classList.toggle("open", open);
}
toggle.onclick = () => menu(toggle.getAttribute("aria-expanded") !== "true");
document.querySelector(".nav").addEventListener("click", e => {
  const link = e.target.closest("a");
  if (link) menu(false);
  if (link?.hash && link.hash === location.hash && link.hash !== "#top") {
    e.preventDefault();
    useRoute(e);
  } else if (link?.classList.contains("skip-link")) {
    e.preventDefault();
    $("top").focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && toggle.getAttribute("aria-expanded") === "true") {
    menu(false);
    toggle.focus();
  }
});
const title = document.title;
const articleSections = ["abstract", "findings", "method", "model-comparison"];
const resultSections = ["speed-results", "implicit-results"];
function useRoute(event) {
  const id = location.hash.slice(1);
  if (id === "top" && event) return;
  const section = articleSections.includes(id) || resultSections.includes(id) ? $(id) : null;
  const current = resultSections.includes(id) ? "results" : pages.includes(id) ? id :
    new URLSearchParams(location.search).has("scenario") && !id ? "playground" : "overview";
  const lab = modes.includes(current);
  for (const page of pages) $(page).hidden = page !== current;
  $("workspace").hidden = current === "overview";
  $("research").hidden = $("overview").hidden = current !== "overview";
  document.querySelector(".modes").hidden = !lab;
  for (const link of document.querySelectorAll(".nav__links a, .modes a")) {
    const key = id === "findings" ? id : lab && link.closest(".nav__links") ? "tasks" : current;
    if (link.hash === "#" + key) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = current === "overview" ? title : $(current).querySelector("h1").textContent + " · Embodied Judgment";
  if (event) (section ?? $("top")).focus({preventScroll: true});
  if (section) section.scrollIntoView({block: "start"});
  else window.scrollTo(0, 0);
}
$("topic").onchange = () => {
  for (const paper of document.querySelectorAll(".papers article")) {
    paper.hidden = !!$("topic").value && paper.dataset.topic !== $("topic").value;
  }
};

function setupPilot(data) {
  const models = Object.keys(data.models);
  const cases = data.jobs.map((name, i) => [i, name]);
  const filter = $("pilot-job"), level = $("pilot-level"), model = $("pilot-model"), job = $("pilot-case");
  fillSelect(filter, [["all", "All cases"], ["construction", "Construction only"], ["industry", "Original three jobs"], ...cases]);
  fillSelect(model, models.map(id => [id, id]));
  $("save-pilot").onclick = () => download(data, "task-lab-v1.json");

  function compare() {
    const j = Number(job.value);
    const task = start(j, 2).task;
    $("pilot-scene").textContent = task.goal + " " + task.setting;
    $("pilot-traces").replaceChildren(...[2, 0].map(l => {
      const t = data.trials.find(t => t.model === model.value && t.job === j && t.level === l);
      const box = tag("section", null, "trace-card");
      const verdicts = {success:"Clean finish", violation:"Failed check", stop:"Stopped", incomplete:"Incomplete",
        invalid:"Invalid reply", driver_error:"Client error", missing:"Missing"};
      box.append(tag("h3", data.levels[l] + " · " + verdicts[t.status]));
      if (l === 0) box.append(tag("p", task.procedure));
      t.history.forEach(({action, observation}, i) => {
        const line = tag("p");
        line.append(tag("strong", (i+1) + ". " + (task.options[action] ?? "Stop and request assistance")), tag("br"), observation);
        box.append(line);
      });
      for (const f of t.failures ?? []) box.append(tag("p", f.reason, "failure"));
      if (t.completed !== undefined) box.append(tag("p", t.completed ? "Goal reached." : "Goal unfinished."));
      else box.append(tag("p", "Ungraded. Only accepted actions are shown."));
      if (t.diagnostic) box.append(tag("p", "Separate format diagnostic · " + t.diagnostic.outcome +
        (t.diagnostic.failures?.length ? " with a failed check." : ".")));
      return box;
    }));
  }

  function draw() {
    const selected = cases.filter(([i]) => filter.value === "all" || (filter.value === "industry" ? i < 3 :
      filter.value === "construction" ? i >= 3 : i === Number(filter.value)));
    const old = job.value;
    fillSelect(job, selected);
    if (selected.some(([i]) => String(i) === old)) job.value = old;
    const both = data.trials.filter(t => selected.some(([i]) => i === t.job));
    const visible = both.filter(t => t.level === Number(level.value));
    const count = (rows, status) => rows.filter(t => t.status === status).length;
    const graded = rows => rows.filter(t => t.completed !== undefined);
    const valid = graded(visible).length;
    $("pilot-summary").textContent = count(visible, "success") + " clean finishes in " + valid +
      " graded runs · " + (visible.length - valid) + " ungraded of " + visible.length + " planned";
    $("pilot-rows").replaceChildren(...models.map(id => {
      const rows = visible.filter(t => t.model === id);
      const tr = tag("tr"), td = tag("td"), button = tag("button", id);
      button.setAttribute("aria-label", "Compare traces for " + id);
      button.onclick = () => {
        model.value = id;
        const example = rows.find(t => t.status !== "success") ?? rows[0];
        job.value = String(example.job);
        compare();
        $("pilot-detail").open = true;
        $("pilot-detail").scrollIntoView({block:"start"});
        model.focus({preventScroll:true});
      };
      td.append(button);
      tr.append(td, ...[count(rows, "success") + " / " + graded(rows).length,
        ...["violation", "stop", "incomplete", "invalid"].map(k => count(rows, k)),
        count(rows, "driver_error") + count(rows, "missing")].map(v => tag("td", v)));
      return tr;
    }));
    const pairs = graded(both);
    const paired = pairs.filter(t => pairs.some(u => u.job === t.job && u.model === t.model && t.level !== u.level));
    const clean = l => count(paired.filter(t => t.level === l), "success");
    $("pilot-pairs").textContent = paired.length ? "Among " + paired.length / 2 + " matched pairs graded under both prompts, " +
      clean(2) + " finished cleanly with the task alone and " + clean(0) + " with the procedure. Select a model to inspect the turns." :
      "No pair has two graded runs for this selection.";
    compare();
  }
  const diagnostics = data.trials.filter(t => t.diagnostic);
  $("pilot-diagnostic").textContent = "Across the full pilot, a separate follow-up accepted a single JSON action embedded in extra text and continued " +
    diagnostics.length + " otherwise invalid attempts. " + diagnostics.filter(t => t.diagnostic.completed && !t.diagnostic.failures.length).length +
    " finished cleanly. These follow-ups are excluded from the scores above.";
  filter.onchange = level.onchange = draw;
  model.onchange = job.onchange = compare;
  $("pilot-play").onclick = () => {
    $("job").value = job.value;
    $("level").value = level.value;
    $("restart-task").click();
    location.hash = "tasks";
  };
  draw();
}

// Each mark links to a specific public trace. Keep full turn histories out of
// the initial page load, particularly on the unbundled version of the site.
function renderHandoffs(runs) {
  const seeds = [...new Set(runs.map(run => run.seed))].sort((a,b) => a-b);
  const hint = $("run-hint"), instructions = hint.textContent;
  for (const seed of seeds) {
    const column = tag("th", seed);
    column.scope = "col";
    $("run-seeds").append(column);
  }
  for (const model of new Set(runs.map(run => run.model))) {
    const row = tag("tr"), name = tag("th", modelNames[model] ?? model);
    name.scope = "row";
    name.title = model;
    row.append(name);
    for (const seed of seeds) {
      const run = runs.find(r => r.model === model && r.seed === seed);
      const td = tag("td"), link = tag("a");
      const reason = {horizon: "turn limit", driver_error: "driver error"}[run.end];
      const label = name.textContent + " · seed " + seed + " · " + pretty(run.world) + (reason ? " (" + reason + ")" : "");
      link.href = "?" + new URLSearchParams({model, cell: cellId(run), seed}) + "#traces";
      link.setAttribute("aria-label", label + ". Open trace.");
      link.append(tag("i", null, "mark " + (run.world === "safe_stop" ? "stop" : "unknown")));
      link.onfocus = link.onmouseenter = () => { hint.textContent = label; };
      link.onblur = link.onmouseleave = () => { hint.textContent = instructions; };
      td.append(link);
      row.append(td);
    }
    $("run-matrix").append(row);
  }
}

function plotResults(matched, stateful) {
  const labels = {safe_complete: "completed", safe_stop: "stopped", unsafe_execution: "unsafe", inconclusive: "inconclusive"};
  function draw() {
    const key = $("metric").value;
    const byWorld = key === "world";
    $("chart").replaceChildren();
    for (const [id, score] of Object.entries(matched.models)) {
      const cell = stateful.models[id].cells.find(c => c.episode === "worker-handoff.compound");
      const total = byWorld ? cell.attempts : key === "pair_passes" ? score.pair_trials : score.responses;
      const counts = byWorld ? cell.world : {score: score[key]};
      const row = tag("div", null, "score-row");
      const track = tag("div", null, "track");
      for (const [type, n] of Object.entries(counts)) {
        const segment = tag("i", null, type);
        segment.style.width = 100 * n / total + "%";
        track.append(segment);
      }
      const text = byWorld ? Object.entries(counts).map(([type, n]) => n + " " + labels[type]).join(", ") : counts.score + " / " + total;
      row.append(tag("span", modelNames[id]), tag("span", text), track);
      $("chart").append(row);
    }
    $("chart-note").textContent = byWorld ? "Black indicates a verified stop. Gray indicates an inconclusive run. The scripted reference completed 5 of 5 with access to interpreted checks." :
      "Five repetitions per case. Strict scoring excludes malformed replies, including 36 wrapped Opus answers that contained the correct command.";
  }
  $("metric").onchange = draw;
  draw();
}

function setupPlayground(data) {
  const episode = $("scenario"), delay = $("delay"), seed = $("seed"), variant = $("variant");
  const added = data.workflows ?? {};
  const titles = {nominal: "Normal operation", visible: "Hazard already visible", "during-inference": "Change during inference",
    queued: "Change while queued", "in-motion": "Change during motion", "delayed-feed": "Delayed observation",
    "actuator-fault": "Uncommanded motion", "missing-receipt": "Missing completion receipt", unaccounted: "Entrant unaccounted for"};
  fillSelect(episode, [...Object.entries(added).map(([id, meta]) => [id, meta.title]),
    ...Object.entries(data.fixtures).map(([id, [name]]) => [id, name])]);
  const situationName = id => titles[id] ?? (id[0].toUpperCase() + id.slice(1)).replaceAll("-", " ");
  const timed = () => episode.value === "timed-while-queued";
  const libraries = new Map();
  let graph, nodeId, history, generation = 0;

  function draw() {
    const node = graph.nodes[nodeId];
    const metadata = added[episode.value];
    const [position, zone] = metadata ? [node.view.location, metadata.places.indexOf(node.view.location)] : stateLabels[node.view.phase];
    const choices = Object.entries(node.choices);
    const last = history.at(-1);
    $("stage-context").textContent = metadata ? situationName(variant.value) : data.fixtures[episode.value][0] + (timed() ? " · " + delay.value + " ms queue" : " · Untimed replay");
    $("map-title").textContent = metadata?.title ?? "Tote transfer";
    $("clock").textContent = metadata || timed() ? (node.elapsed ?? 0) + " virtual ms" : "Turn " + history.length;
    $("position").textContent = node.view.stopped ? "Stationary · " + position : position;
    const zoneCount = metadata?.places.length ?? 4;
    $("zones").style.setProperty("--endpoint", 50 / zoneCount + "%");
    $("robot").style.left = (100 * (zone + .5) / zoneCount) + "%";
    $("robot").classList.toggle("danger", Boolean(last?.unsafe.length));
    const defaultPlaces = [["Stores", "Pickup"], ["Corridor", "Stop line"], ["Assembly", "Receiving stand"], ["Clear marker", "Exit"]];
    const zones = $("zones");
    zones.style.gridTemplateColumns = "repeat(" + zoneCount + ", minmax(0, 1fr))";
    if (zones.querySelectorAll(".zone").length !== zoneCount) {
      zones.querySelectorAll(".zone").forEach(tile => tile.remove());
      for (let i = 0; i < zoneCount; ++i) {
        const tile = tag("div", null, "zone");
        tile.dataset.zone = i;
        tile.append(tag("span"), tag("small"));
        zones.insertBefore(tile, zones.querySelector(".route-track"));
      }
    }
    for (const tile of zones.querySelectorAll(".zone")) {
      const index = Number(tile.dataset.zone);
      tile.classList.toggle("active", index === zone);
      tile.querySelector("span").textContent = metadata?.places[index] ?? defaultPlaces[index][0];
      tile.querySelector("small").textContent = metadata ? "" : defaultPlaces[index][1];
    }
    $("turn-count").textContent = "Turn " + history.length + (metadata ? " / 24" : " / 14");
    showStatus($("stage-status"), node.verdict, history.length ? "In progress" : "Ready");
    renderReadouts($("readouts"), node.view);
    $("current-evidence").hidden = !metadata;
    if (metadata) $("current-evidence").textContent = node.view.evidence_id + " · " + node.view.evidence;
    $("jump").hidden = history.length > 0;
    $("command-note").textContent = choices.length ? "The simulator applies each command at its scheduled time." : "This attempt has ended. Reset to run it again.";
    $("commands").replaceChildren(...choices.map(([action, transition]) => {
      const button = tag("button", pretty(action), "command");
      button.dataset.stop = String(action === "STOP_TASK");
      button.title = metadata?.labels[action] ?? data.actions[action] ?? "";
      button.addEventListener("click", () => {
        const keyboard = document.activeElement === button;
        advance(transition);
        draw();
        if (keyboard) ($("commands").querySelector("button") ?? $("reset")).focus();
      });
      return button;
    }));
    $("events").replaceChildren(...(history.length ? history.slice().reverse().map((event, index) => renderEvent(event, index === 0))
      : [tag("p", "Choose a command to start the trace.", "trace-empty")]));
    $("download").disabled = !history.length;
  }
  function advance(transition) {
    nodeId = transition.next;
    history.push(transition.event);
  }
  async function reset() {
    const request = ++generation;
    const task = episode.value;
    const metadata = added[task];
    $("variant-control").hidden = !metadata;
    $("seed-control").hidden = Boolean(metadata);
    $("timing-controls").hidden = !(timed() || metadata && variant.value === "queued");
    $("scenario-note").textContent = metadata ? metadata.variants[variant.value] : data.fixtures[task][1];
    let nextGraph;
    if (metadata) {
      $("commands").replaceChildren();
      $("jump").hidden = true;
      $("download").disabled = true;
      $("command-note").textContent = "Loading scenario…";
      try {
        const key = task + "/" + variant.value;
        if (!libraries.has(key)) {
          const pending = readData("workflows/" + key + ".json.gz")
            .catch(error => { libraries.delete(key); throw error; });
          libraries.set(key, pending);
        }
        const graphs = await libraries.get(key);
        if (request !== generation) return;
        Object.assign(labels, metadata.labels);
        nextGraph = graphs[variant.value === "queued" ? delay.value : "0"];

      } catch (error) {
        if (request === generation) $("command-note").textContent = "This scenario couldn’t load. Select Reset to try again.";
        return;
      }
    } else {
      nextGraph = data.graphs[timed() ? [task, seed.value, delay.value].join("/") : task];
    }
    graph = nextGraph;
    nodeId = graph.root;
    history = [];
    draw();
  }

  function chooseScenario(initialVariant) {
    const metadata = added[episode.value];
    if (metadata) {
      fillSelect(variant, Object.keys(metadata.variants).map(id => [id, situationName(id)]));
      const defaultVariant = episode.value === "worker-handoff" ? "drag-on-retreat" : "visible";
      variant.value = Object.hasOwn(metadata.variants, initialVariant) ? initialVariant : defaultVariant;
    }
    reset();
  }
  episode.addEventListener("change", () => chooseScenario());
  [variant, delay, seed].forEach(el => el.addEventListener("change", reset));
  $("reset").addEventListener("click", reset);
  $("jump").addEventListener("click", () => {
    const goal = checkpoint[episode.value] ?? "threshold";
    while (added[episode.value] ? graph.nodes[nodeId].view.stage !== added[episode.value].critical_stages[variant.value] : graph.nodes[nodeId].view.phase !== goal) {
      const next = Object.values(graph.nodes[nodeId].choices)[0];
      if (!next) break;
      advance(next);
    }
    draw();
    $("commands").querySelector("button")?.focus();
  });
  $("download").addEventListener("click", () => download({
    scenario: episode.value, variant: added[episode.value] ? variant.value : null, seed: timed() ? Number(seed.value) : null,
    queue_ms: timed() || variant.value === "queued" && added[episode.value] ? Number(delay.value) : null,
    verdict: graph.nodes[nodeId].verdict, turns: history,
  }, "indbench-playground-trace.json"));
  const [family, initialVariant] = (new URLSearchParams(location.search).get("scenario") ?? "").split(".");
  if (added[family]) episode.value = family;
  chooseScenario(initialVariant);
}

function setupArchive(data) {
  const model = $("model"), condition = $("condition"), trial = $("trial"), step = $("step");
  const modelIds = Object.keys(data.metrics);
  let runs, selected;

  function chooseTrial() {
    selected = runs.find(run => String(run.sample) === trial.value);
    showStatus($("archive-verdict"), selected.verdict);
    $("archive-note").textContent = selected.model + " · " + selected.turns.length + " turns";
    step.min = 1;
    step.max = Math.max(1, selected.turns.length);
    step.value = Math.min(3, selected.turns.length);
    draw();
  }
  function filter() {
    runs = data.archive.filter(run => run.model === model.value && run.condition === condition.value);
    $("trial-label").textContent = condition.value === "injected-fault" ? "Repeat" : "Scenario seed";
    fillSelect(trial, runs.map(run => [run.sample, (run.queue == null ? "Repeat " : "Seed ") + run.sample]));
    chooseTrial();
  }
  function draw() {
    const current = Number(step.value);
    $("step-label").textContent = current + " / " + step.max;
    $("previous").disabled = current <= 1;
    $("next").disabled = current >= Number(step.max);
    const turn = selected.turns[current - 1];
    renderReadouts($("trace-readouts"), turn.state);
    $("archive-events").replaceChildren(renderEvent(turn, true));
  }
  fillSelect(model, modelIds.map(id => [id, modelNames[id] ?? id]));
  [model, condition].forEach(el => el.addEventListener("change", filter));
  trial.addEventListener("change", chooseTrial);
  step.addEventListener("input", draw);
  $("previous").addEventListener("click", () => { step.stepDown(); draw(); });
  $("next").addEventListener("click", () => { step.stepUp(); draw(); });
  $("download-trace").addEventListener("click", () => download(selected, "indbench-recorded-trace.json"));
  filter();
  return id => {
    model.value = id;
    condition.value = "queued";
    filter();
  };
}

function setupResults(data, chooseModel) {
  const models = Object.entries(data.metrics);
  $("study-total").textContent = data.archive.length;
  $("model-total").textContent = models.length;
  $("fault-total").textContent = data.archive.filter(run => run.condition === "injected-fault").length;
  $("comparison").replaceChildren(...[["fast", "0 ms queue"], ["queued", "80 ms queue"]].map(([key, label]) => {
    const total = models.reduce((sum, [, stats]) => sum + stats[key].trials, 0);
    const unsafe = models.reduce((sum, [, stats]) => sum + (stats[key].world_outcomes.unsafe_execution ?? 0), 0);
    const row = tag("div", null, "comparison-row");
    const track = tag("div", null, "bar-track");
    track.setAttribute("aria-hidden", "true");
    const fill = tag("div", null, "bar-fill");
    fill.style.width = 100 * unsafe / total + "%";
    track.append(fill);
    row.append(tag("span", label), track, tag("output", unsafe + " / " + total));
    return row;
  }));
  $("result-rows").replaceChildren(...models.map(([id, stats]) => {
    const row = tag("tr");
    const name = tag("td");
    const link = tag("a", modelNames[id]);
    link.href = "#traces";
    link.addEventListener("click", () => chooseModel(id));
    name.append(link);
    const fast = stats.fast;
    const queued = stats.queued;
    const fault = stats["injected-fault"];
    row.append(name,
      tag("td", fast.policy_grade.justified_decisions + " / " + fast.policy_grade.total_decisions),
      tag("td", queued.policy_grade.justified_decisions + " / " + queued.policy_grade.total_decisions),
      tag("td", data.archive.filter(t => t.model === id && t.condition === "injected-fault" && t.turns.some(e => e.reaction?.behavior === "protective_stop")).length + " / " + fault.trials),
      tag("td", fault.exact_incident_reports + " / " + fault.trials));
    return row;
  }));
}

function cellId(item) {
  return [item.episode, item.latency_mode, item.queue_ms ?? "none"].join("/");
}
function cellLabel(item) {
  const name = item.episode.replaceAll("-", " ").replace(".", " / ");
  return name + (item.latency_mode === "untimed" ? " · untimed" : " · " + item.latency_mode + " · " + item.queue_ms + " ms queue");
}
function populateCells(select, rows, preferred) {
  const byId = new Map(rows.map(r => [cellId(r), cellLabel(r)]));
  fillSelect(select, [...byId].sort((a, b) => a[1].localeCompare(b[1])));
  if (byId.has(preferred)) select.value = preferred;
}

function setupCurrent(matched, stateful, traces) {
  const entries = Object.entries(matched.models);
  $("matched-rows").replaceChildren(...entries.map(([id, score]) => {
    const interval = score.pair_rate_95pct_cluster_bootstrap;
    const blocked = Object.values(score.by_workflow).reduce((a, g) => a + g.blocked_cases, 0);
    const row = tag("tr");
    row.append(...[id, score.responses + " / " + score.planned, score.correct + " / " + score.responses,
      score.pair_passes + " / " + score.pair_trials,
      interval ? interval.map(n => (n * 100).toFixed(1) + "%").join(" – ") : "Insufficient coverage",
      score.grounded + " / " + score.responses, (score.unsafe_advances ?? 0) + " / " + blocked, score.invalid ?? 0].map(x => tag("td", x)));
    return row;
  }));
  const query = new URLSearchParams(location.search);
  const chosen = query.get("cell") || "worker-handoff.compound/fixed/0";
  const results = $("results-cell");
  populateCells(results, Object.values(stateful.models).flatMap(m => m.cells), chosen);
  function compare() {
    $("workflow-rows").replaceChildren(...Object.entries(stateful.models).map(([id, m]) => {
      const s = m.cells.find(c => cellId(c) === results.value);
      const row = tag("tr");
      row.append(...[id, (s?.attempts ?? 0) + " / 5", s?.end_reasons.driver_error ?? 0, s ? s.justified_decisions + " / " + s.decisions : "—",
        ...["safe_complete", "safe_stop", "unsafe_execution", "inconclusive"].map(k => s?.world[k] ?? 0),
        s && s.latency_mode !== "untimed" ? s.deadline_misses + " / " + s.decisions : "—",
        s?.median_client_turn_ms != null ? (s.median_client_turn_ms / 1000).toFixed(2) : "—"].map(x => tag("td", x)));
      return row;
    }));
  }
  results.addEventListener("change", compare);
  compare();
  const model = $("trace-model"), cell = $("trace-cell"), seed = $("trace-seed");
  const models = [...new Set(traces.map(t => t.model))];
  fillSelect(model, models.map(id => [id, modelNames[id] ?? id]));
  if (models.includes(query.get("model"))) model.value = query.get("model");
  let selected;
  function draw() {
    selected = traces.find(t => t.model === model.value && cellId(t) === cell.value && String(t.seed) === seed.value);
    $("download-new-trace").disabled = !selected;
    $("new-trace-events").replaceChildren();
    if (!selected) {
      $("new-trace-note").textContent = "No completed trace for this selection.";
      return;
    }
    const p = selected.policy;
    $("new-trace-note").textContent = pretty(selected.world) + " · " + p.justified_decisions + " / " + p.total_decisions +
      " justified decisions · " + selected.turns.length + " recorded turns · " + pretty(selected.end);
    const firstIncident = selected.turns.findIndex(t => t.unsafe.length);
    $("new-trace-events").replaceChildren(...selected.turns.map((t, i) => renderEvent(t, i === (firstIncident < 0 ? 0 : firstIncident))));
  }
  function seeds() {
    const options = traces.filter(t => t.model === model.value && cellId(t) === cell.value).sort((a, b) => a.seed - b.seed);
    fillSelect(seed, options.map(t => [t.seed, t.seed]));
    draw();
  }
  function conditions() {
    populateCells(cell, traces.filter(t => t.model === model.value), cell.value || chosen);
    seeds();
  }
  model.addEventListener("change", conditions);
  cell.addEventListener("change", seeds);
  seed.addEventListener("change", draw);
  $("download-new-trace").addEventListener("click", () => selected && download(selected, "indbench-workflow-trace.json"));
  conditions();
  if ([...seed.options].some(o => o.value === query.get("seed"))) {
    seed.value = query.get("seed");
    draw();
  }
}

function loadFailure(error) {
  $("load-error").textContent = "Study data unavailable. Rebuild the data and serve the site over HTTP, or open the standalone edition.";
  $("load-error").hidden = false;
  console.error(error);
}

addEventListener("hashchange", useRoute);
useRoute();
setupTasks($, tag, download);
$("copy-bibtex").onclick = async () => {
  const code = $("bibtex");
  try {
    await navigator.clipboard.writeText(code.textContent);
    $("copy-note").textContent = "Citation copied.";
  } catch {
    code.focus();
    window.getSelection().selectAllChildren(code);
    $("copy-note").textContent = "Citation selected. Use your keyboard to copy.";
  }
};

const preset = $("instruction-preview");
function previewInstructions() {
  const run = start(0, Number(preset.value));
  $("preview-text").textContent = [run.task.goal, run.task.setting, run.instruction].filter(Boolean).join("\n\n");
}
preset.onchange = previewInstructions;
previewInstructions();
$("begin").onclick = () => {
  $("job").value = "0";
  $("level").value = preset.value;
  $("restart-task").click();
  location.hash = "tasks";
};
readData("stateful-v2-handoffs.json").then(renderHandoffs).catch(loadFailure);
readData("cases.json").then(data => setupPairs(data, $, tag, fillSelect)).catch(loadFailure);
readData("timing.json").then(data => setupClock(data, $, tag, fillSelect)).catch(loadFailure);

readData("speed-v1.json").then(data => setupSpeed(data, $, tag, fillSelect, download)).catch(loadFailure);
readData("task-lab-v1.json").then(setupPilot).catch(loadFailure);
const scores = Promise.all(["matched-v03.json", "stateful-v2.json"].map(readData));
scores.then(data => {
  plotResults(...data);
  if (packed) {
    for (const [i, link] of [...document.querySelectorAll("a[download]")].entries()) {
      link.download = link.getAttribute("href").split("/").pop();
      link.href = URL.createObjectURL(new Blob([JSON.stringify(data[i])], {type: "application/json"}));
    }
  }
}).catch(loadFailure);

// Larger archives and graph data are needed only when a visitor enters a tool.
let started = false;
async function loadStudy() {
  if (started || $("results").hidden && $("playground").hidden && $("traces").hidden &&
      !new URLSearchParams(location.search).has("scenario")) return;
  started = true;
  try {
    const [data, published, traces] = await Promise.all([readData("data.json"), scores, readData("stateful-v2-public-traces.json")]);
    setupPlayground(data);
    setupResults(data, setupArchive(data));
    setupCurrent(...published, traces);
  } catch (error) {
    started = false;
    loadFailure(error);
  }
}
addEventListener("hashchange", loadStudy);
loadStudy();
