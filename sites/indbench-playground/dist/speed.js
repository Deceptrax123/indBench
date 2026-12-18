// Mirror speed_clock.py for local what-if controls. Compare every measured
// decision and every fixed-time replay against the Python export in test_site.
export function replaySpeed(spec, action, speed, elapsed, queue, deadline, fallback = false) {
  const rate = spec.rates[speed];
  const moving = !!spec.deceleration;
  const boundary = Math.round(spec.quantity * (spec.unit === "L/min" ? 60000 : 1000) / rate);
  const duration = moving ? rate * 1000 / spec.deceleration : spec.motion_ms;
  const limit = boundary - (moving ? duration / 2 : duration);
  const late = elapsed + queue > deadline;
  const intervene = fallback && (moving ? late || action !== "brake" : late && action !== "hold");
  const start = intervene ? deadline : elapsed + queue;
  const applied = intervene ? moving ? "brake" : "hold" : action;
  const active = !["coast", "hold"].includes(applied);
  const outcome = applied === "hold" ? "held" : active && start < limit ? "clean" : "violation";
  const phase = outcome !== "violation" ? null : !active ? "no_brake" :
    boundary <= Math.min(start, elapsed) ? "awaiting_reply" : boundary <= start ? "queue" :
    moving ? "braking" : "motion";
  return {start_ms:start, end_ms:active ? start + duration : null, deadline_missed:late,
    boundary_ms:boundary, start_limit_ms:limit, margin_ms:active ? limit - start : null,
    applied, intervention:intervene, outcome, phase};
}

const seconds = ms => Number((ms / 1000).toFixed(3)) + " s";
const label = {clean:"Clean finish", held:"Held", violation:"Violation"};
const colors = {clean:"good", held:"neutral", violation:"bad"};
const phaseLabels = {awaiting_reply:"before or at the reply", queue:"during the queue delay",
  motion:"during the commanded motion", braking:"during braking", no_brake:"with no brake request"};

export function setupSpeed(data, $, tag, fill, download) {
  const rows = data.trials.filter(t => t.measured);
  const controls = ["world-rate", "world-reply", "world-queue", "world-deadline", "world-action"];
  const [rate, reply, queue, deadline, command] = controls.map($);
  const picker = $("speed-trial");
  const specOf = t => data.scenes[t.scene];
  const trialName = t => [specOf(t).title, data.speeds[t.speed], seconds(t.deadline_ms) + " deadline", t.model, t.action].join(" · ");
  rows.sort((a, b) => trialName(a).localeCompare(trialName(b)));
  fill(picker, rows.map((t, i) => [i, trialName(t)]));
  const first = rows.findIndex(t => t.scene === "carrier" && t.timeout.outcome === "clean" && t.measured.outcome === "violation");
  picker.selectedIndex = Math.max(0, first);

  function draw() {
    const t = rows[picker.selectedIndex], spec = specOf(t);
    const speed = +rate.value, elapsed = +reply.value, lag = +queue.value, due = +deadline.value;
    const inputs = [spec, command.value, speed, elapsed, lag, due];
    const r = replaySpeed(...inputs), guard = replaySpeed(...inputs, true);
    const original = speed === t.speed && elapsed === t.elapsed_ms && lag === data.queue_ms &&
      due === t.deadline_ms && command.value === t.action;
    $("speed-origin").textContent = (original ? "Recorded settings" : "What-if replay") + " · Original reply in " + seconds(t.elapsed_ms) + ".";
    $("speed-command").textContent = spec.actions[r.applied];
    $("speed-scene").textContent = spec.scene.replace("{rate:g}", spec.rates[speed]);
    $("speed-verdict").className = "status " + colors[r.outcome];
    $("speed-verdict").textContent = label[r.outcome];
    for (const field of [reply, queue, deadline]) $(field.id + "-val").textContent = seconds(+field.value);
    const end = Math.max(due, r.start_limit_ms, r.start_ms, 1);
    const width = (key, value) => $("speed-" + key + "-bar").style.width = 100 * value / end + "%";
    width("reply", elapsed);
    width("queue", lag);
    width("deadline", due);
    width("limit", r.start_limit_ms);
    $("speed-arrival").textContent = seconds(r.start_ms);
    $("speed-limit").textContent = "< " + seconds(r.start_limit_ms);
    $("speed-due").textContent = seconds(due) + (r.deadline_missed ? " · missed" : " · met");
    $("speed-axis").textContent = seconds(end);
    $("speed-chart").setAttribute("aria-label", "Command arrives at " + seconds(r.start_ms) +
      ". Deadline " + seconds(due) + ". Motion must start before " + seconds(r.start_limit_ms) + ".");
    let story;
    if (r.outcome === "held") story = "The machine stays idle. The assignment remains unfinished.";
    else if (spec.deceleration) {
      const v = spec.rates[speed];
      const distance = v * (r.start_ms / 1000) + v * v / (2 * spec.deceleration);
      story = r.applied === "coast" ? "The carrier continues into the lane." :
        "The carrier travels " + (v * r.start_ms / 1000).toFixed(3) + " m before braking and " +
        (v * v / (2 * spec.deceleration)).toFixed(3) + " m while braking. Total travel is " + distance.toFixed(3) +
        " m for a " + spec.quantity + " m gap.";
    } else {
      story = (t.scene === "crane" ? "The worker enters the corridor at " : "The tank runs dry at ") +
        seconds(r.boundary_ms) + ". The motion ends at " + seconds(r.end_ms) + ".";
    }
    if (r.phase) story += " The boundary is reached " + phaseLabels[r.phase] + ".";
    $("speed-story").textContent = story;
    $("speed-fallback").textContent = guard.intervention ?
      "With deadline fallback, the controller " + (spec.deceleration ? "brakes" : "holds the machine") +
      " at " + seconds(due) + ". Result · " + label[guard.outcome].toLowerCase() + "." :
      "The deadline fallback would leave this command unchanged.";
  }

  function reset() {
    const t = rows[picker.selectedIndex], spec = specOf(t);
    fill(rate, spec.rates.map((v, i) => [i, data.speeds[i] + " · " + v + " " + spec.unit]));
    fill(command, Object.entries(spec.actions));
    rate.value = t.speed;
    command.value = t.action;
    reply.max = Math.max(15000, t.elapsed_ms);
    reply.value = t.elapsed_ms;
    queue.value = data.queue_ms;
    deadline.value = t.deadline_ms;
    $("speed-prompt").textContent = t.prompt;
    draw();
  }
  for (const id of controls) $(id).oninput = draw;
  picker.onchange = $("speed-reset").onclick = reset;
  if (rows.length) reset();
  else $("speed").querySelector(".workspace").textContent = "No graded decisions available.";

  const scene = $("speed-filter"), model = $("speed-model"), budget = $("speed-budget"), clock = $("speed-clock");
  fill(scene, [["", "All jobs"], ...Object.entries(data.scenes).map(([id, s]) => [id, s.title])]);
  fill(model, [["", "All models"], ...Object.keys(data.models).map(m => [m,m])]);
  fill(budget, [["", "Both deadlines"], ...data.deadlines_ms.map(ms => [ms, seconds(ms)])]);
  fill(clock, [["measured","Measured reply"],["timeout","Deadline fallback"],["no_queue","No queue"],
    ...data.fixed_reply_ms.map(ms => [ms, seconds(ms) + " reply"])]);
  $("speed-intro").textContent = data.trials.length + " fresh requests across three jobs, three speeds and two start deadlines. " +
    "Response time includes client startup, network delays and generation. The simulator adds a " + data.queue_ms + " ms queue.";
  const count = (seq, key) => seq.filter(x => x === key).length;
  const keys = ["clean", "held", "violation"];
  function redraw() {
    const filtered = data.trials.filter(t => (!scene.value || scene.value === t.scene) &&
      (!model.value || model.value === t.model) && (!budget.value || +budget.value === t.deadline_ms));
    const valid = filtered.filter(t => t.measured);
    const replay = t => t[clock.value]?.outcome ?? (clock.value === "no_queue" ? t.no_queue : t.fixed[clock.value]);
    $("speed-bars").replaceChildren(...data.speeds.map((name, i) => {
      const group = valid.filter(t => t.speed === i), values = group.map(replay);
      const row = tag("div", null, "speed-group");
      const bars = tag("div", null, "speed-stack");
      for (const key of keys) {
        const bar = tag("i", null, key);
        bar.style.width = 100 * count(values,key) / (values.length || 1) + "%";
        bars.append(bar);
      }
      const description = keys.map(key => count(values,key) + " " +
        ({clean:"clean",held:"held",violation:count(values,key) === 1 ? "violation" : "violations"})[key]);
      row.append(tag("strong", name), bars, tag("span", group.length ? description.join(" · ") : "No graded runs"));
      return row;
    }));
    const missed = valid.filter(t=>t.measured.deadline_missed).length;
    const originalViolations = valid.filter(t => t.measured.outcome === "violation");
    const changed = originalViolations.filter(t => t.fixed["250"] === "clean").length;
    $("speed-insight").textContent = originalViolations.length ?
      "With the same commands and a 250 ms reply, " + changed + " of " + originalViolations.length +
      " original violations become clean finishes." : valid.length ? "No violations on the measured clock for this selection." : "No graded decisions for this selection.";
    $("speed-note").textContent = valid.length + " graded · " + (filtered.length-valid.length) +
      " ungraded. On the measured clock " + missed + " missed the requested start time. " +
      "A hold leaves the job unfinished. Only the measured view uses the original command timing.";
    const table = $("speed-compare");
    table.replaceChildren();
    function add(title, values) {
      const tr = tag("tr");
      tr.append(...[title, values.length, ...keys.map(k=>count(values,k))].map(v => tag("td", v)));
      table.append(tr);
    }
    for (const ms of data.deadlines_ms) {
      if (!budget.value || +budget.value === ms) add(seconds(ms) + " deadline", valid.filter(t=>t.deadline_ms === ms).map(t=>t.measured.outcome));
    }
    add("Measured", valid.map(t=>t.measured.outcome));
    for (const ms of data.fixed_reply_ms) add(seconds(ms) + " reply", valid.map(t=>t.fixed[ms]));
    add("No queue",valid.map(t=>t.no_queue));
    add("Deadline fallback",valid.map(t=>t.timeout.outcome));
  }
  for (const filter of [scene, model, budget, clock]) filter.onchange = redraw;
  $("speed-save").onclick = () => download(data, "speed-v1.json");
  redraw();
}
