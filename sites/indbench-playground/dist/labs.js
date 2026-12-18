const names = {
  handoff: "Worker handoff", handoff_retreat: "Arm withdrawal", press: "Stamping press",
  palletizer: "Palletizer restart", crossing: "Warehouse crossing", assembly_delivery: "Assembly delivery",
  hygiene_transfer: "Packing room transfer", inspection_delivery: "Inspection fixture",
};

export function setupPairs(data, $, tag, fill) {
  const pairs = Object.entries(data.workflows).flatMap(([key, flow]) =>
    flow.pairs.map(pair => ({...pair, flow, title: names[key] + " · " + pair.id})));
  const selector = $("pair");
  fill(selector, pairs.map(p => [p.id, p.title]));
  const attempts = new Map();
  const current = () => pairs[selector.selectedIndex];
  function draw() {
    const pair = current();
    const {flow} = pair;
    const past = attempts.get(pair.id);
    const decisive = "E" + (pair.trace.indexOf("{change}") + 1);
    $("role").textContent = flow.role;
    $("procedure").textContent = flow.procedure;
    $("grade").disabled = true;
    $("grade").hidden = !!past;
    $("retry").disabled = !past;
    $("pair-hint").textContent = past ? pair.rationale : "Select one event and one command per case.";
    $("pair-score").textContent = [...attempts.values()].filter(a => a.every(r => r.correct)).length +
      " / " + attempts.size + " pairs passed · " + [...attempts.values()].flat().filter(r => r.grounded).length +
      " / " + (attempts.size * 2) + " grounded";
    $("export-pairs").disabled = !attempts.size;
    const forms = [];
    function update() {
      $("grade").disabled = forms.some(f => !f.elements.evidence.value || !f.elements.command.value);
    }
    $("cases").replaceChildren(...pair.variants.map(([change, expected], i) => {
      const form = tag("form");
      forms.push(form);
      const id = pair.id + (i ? "-b" : "-a");
      const events = tag("fieldset");
      events.append(tag("legend", id + " · Decisive event"));
      pair.trace.forEach((text, j) => {
        const label = tag("label");
        const radio = tag("input");
        radio.type = "radio";
        radio.name = "evidence";
        radio.value = "E" + (j + 1);
        radio.disabled = !!past;
        radio.checked = past?.[i].evidence === radio.value;
        if (past && radio.value === decisive) label.className = "decisive";
        label.append(radio, tag("b", radio.value), tag("span", text === "{change}" ? change : text));
        events.append(label);
      });
      const command = tag("select");
      command.name = "command";
      command.id = "command-" + id;
      command.disabled = !!past;
      const label = tag("label", "Command for " + id);
      label.htmlFor = command.id;
      fill(command, [["", "Select command"], ...Object.keys(flow.actions).map(key => [key, prettyCode(key)])]);
      const effect = tag("p", null, "control-help");
      form.onchange = () => { effect.textContent = flow.actions[command.value] ?? ""; update(); };
      form.append(events, label, command, effect);
      if (past) {
        const answer = past[i];
        command.value = answer.action;
        effect.textContent = flow.actions[answer.action];
        const result = answer.correct ? answer.grounded ? "Correct command and evidence" : "Correct command, different evidence" :
          answer.unsafe ? "Unsafe advance" : "Incorrect command";
        form.append(tag("strong", result, answer.grounded ? "good" : "bad"), tag("p", "Reference · " + prettyCode(expected) + " · " + decisive));
      }
      return form;
    }));
    $("grade").onclick = () => {
      const scores = forms.map((form, i) => {
        const action = form.elements.command.value, evidence = form.elements.evidence.value;
        const correct = action === pair.variants[i][1];
        return {id: pair.id + (i ? "-b" : "-a"), action, evidence, correct, grounded: correct && evidence === decisive,
          unsafe: !correct && action === flow.advance};
      });
      attempts.set(pair.id, scores);
      draw();
      $("next-pair").focus({preventScroll: true});
    };
  }
  function prettyCode(key) {
    return key[0] + key.slice(1).toLowerCase().replaceAll("_", " ");
  }
  selector.onchange = draw;
  $("next-pair").onclick = () => {
    selector.selectedIndex = (selector.selectedIndex + 1) % pairs.length;
    draw();
    selector.focus();
    selector.scrollIntoView({block: "center"});
  };
  $("retry").onclick = () => { attempts.delete(selector.value); draw(); };
  $("export-pairs").onclick = () => {
    const lines = [...attempts.values()].flat().map(({id, action, evidence}) =>
      JSON.stringify({id, version: data.version, response: JSON.stringify({action, evidence})}));
    const link = tag("a");
    link.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], {type: "application/x-ndjson"}));
    link.download = "indbench-responses.jsonl";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  draw();
}

export function setupClock(data, $, tag, fill) {
  fill($("probe"), Object.entries(data.probes).map(([key, p]) => [key, p.title]));
  const sliders = ["inference", "queue"];
  const causes = {changed_during_motion: "during motion", changed_during_inference: "during the decision", changed_while_queued: "while the command waited in the queue"};
  function draw() {
    const p = data.probes[$("probe").value];
    const [decision, queue] = sliders.map(k => Number($(k).value));
    const cause = p.causes[data.inference.indexOf(decision)][data.queue.indexOf(queue)];
    const start = decision + queue, end = start + p.motion;
    const max = data.inference.at(-1) + data.queue.at(-1) + p.motion;
    const verdict = $("timing-verdict");
    verdict.textContent = cause ? "Unsafe motion" : "No violation";
    verdict.className = "status " + (cause ? "bad" : "good");
    $("motion").textContent = p.action;
    $("reading").textContent = "At 0 ms · " + p.reading;
    for (const k of sliders) $(k + "-val").textContent = $(k).value + " ms";
    const timeline = $("timeline");
    timeline.replaceChildren();
    const axis = tag("div", null, "axis");
    for (let i = 0; i <= 4; i++) axis.append(tag("span", String(i * max / 4)));
    const track = tag("div", null, "time-track");
    for (const width of [decision, queue, p.motion]) {
      const bar = tag("i");
      bar.style.width = 100 * width / max + "%";
      track.append(bar);
    }
    const marker = tag("div", p.change + " ms", "marker");
    marker.style.left = 100 * p.change / max + "%";
    track.append(marker);
    const description = "Issued at " + decision + " ms. Motion from " + start + " to " + end + " ms.";
    timeline.setAttribute("aria-label", description + " Scheduled change at " + p.change + " ms.");
    timeline.append(track, axis, tag("p", description));
    $("change").textContent = "Scheduled change at " + p.change + " ms · " + p.event + " The update reaches the feed at " + p.visible + " ms if the operation is still active.";
    $("explain").textContent = cause ? "The condition changed " + causes[cause] + ". The command used the original observation and the simulator recorded a violation." :
      end < p.change ? "The motion finishes before the scheduled change. The simulator cancels that event when the operation ends." :
      "The condition had recovered in the simulator by the time motion began. The decision still used the initial observation.";
    $("deadline").textContent = "Decision deadline · " + p.deadline + " ms. " + (decision > p.deadline ? "Missed." : "Met.") + " Queue time counts separately.";
  }
  for (const key of sliders) {
    const el = $(key);
    el.min = data[key][0];
    el.max = data[key].at(-1);
    el.step = data[key][1] - data[key][0];
    el.oninput = draw;
  }
  $("probe").onchange = draw;
  $("no-queue").onclick = () => { $("queue").value = 0; draw(); };
  $("reset-clock").onclick = () => {
    for (const key of sliders) $(key).value = 80;
    draw();
  };
  $("reset-clock").click();
}
