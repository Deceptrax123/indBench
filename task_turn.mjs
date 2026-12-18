// Rebuild one Task lab state from the observed action history, without a browser.
import {readFileSync} from "node:fs";
import {jobs, start, horizon} from "./sites/indbench-playground/dist/tasks.js";

const input = JSON.parse(readFileSync(0, "utf8"));
if (input.catalog) {
  console.log(JSON.stringify({horizon, jobs: jobs.map(j => j.name)}));
} else {
  const {job, level, actions} = input;
  const run = start(job, level);
  let result = null;
  for (const action of actions) result = run.step(action);
  console.log(JSON.stringify({result, history: run.history, menu: Object.keys(run.actions),
    prompt: result ? null : run.prompt()}));
}
