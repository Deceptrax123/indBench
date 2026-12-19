# Decision making in the Physical World

[**Embodied Judgment**](https://deceptrax123.github.io/embodied-judgment/) · [Results](https://deceptrax123.github.io/embodied-judgment/#results) · [World speed](https://deceptrax123.github.io/embodied-judgment/#speed)

Benchmarking how AI agents make decisions and act in the physical world.

Use Python 3.10 or newer.

## Live monitor

```bash
python3 monitor.py
```

Open `http://127.0.0.1:8788/`. The monitor waits for run logs. If you use a custom log location, pass the same `--run-dir PATH` to the monitor and runner.

## Verify the harness

```bash
python3 benchmark.py verify
python3 -B -m unittest discover
```

## Run matched cases

```bash
python3 benchmark.py run --backend claude --model CLAUDE_MODEL_ID --scope multi-room
python3 benchmark.py run --backend codex --model OPENAI_MODEL_ID --scope multi-room
python3 benchmark.py score runs/RUN_ID/responses.jsonl
```

Use a model available in the signed-in client. Omit `--scope` to include all cases. The runner prints its log folder when it starts.

## Run a stateful replay

```bash
python3 replay.py list
python3 replay.py run reroute --backend reference
python3 replay.py run recovery-gate-fault --backend reference
python3 replay.py audit runs/RUN_ID/report.json
```

Use `--backend claude` or `--backend codex` with `--model MODEL_ID` for a model run.

## Run timed replays and evidence checks

```bash
python3 replay.py run timed-while-queued --backend reference --inference-ms 80 --queue-ms 80
python3 replay.py run timed-during-inference --backend reference --inference-ms 110 --queue-ms 80
python3 protocol_verify.py ssm evidence.json
python3 protocol_verify.py clock-order timestamps.json
python3 -m unittest test_protocol_verify test_replay test_monitor
```

## Run the revised benchmark

```bash
python3 -B benchmark.py review --pair HR04
python3 -B replay.py show worker-handoff.drag-on-retreat
python3 -B replay.py run worker-handoff.compound --backend manual
python3 -B replay.py run worker-handoff.queued --backend codex --model OPENAI_MODEL_ID --latency-mode measured
python3 -B audits/verify_revision.py
python3 -B replay_study.py controls runs/workflow-controls
```

Run the subscription baselines from the project root after signing in to both clients. Each study writes its plan before the first request. Reuse its directory to resume unstarted trials with the same inputs. The live monitor reads the individual run folders under `runs/`.

```bash
python3 -B baseline_study.py run runs/matched-study --lanes-per-model 4
python3 -B replay_study.py models runs/stateful-study --arm fixed --lanes-per-model 3
python3 -B replay_study.py models runs/stateful-study --arm measured --lanes-per-model 3
python3 -B baseline_study.py report runs/matched-study
python3 -B replay_study.py report runs/stateful-study
python3 -B audits/summarize_release.py runs/matched-study runs/stateful-study --output results
```

Use `--latency-mode fixed --inference-ms 80 --queue-ms 0` and `--queue-ms 80` for the controlled timing comparison. Use `--latency-mode measured --latency-scale 1` for end-to-end client timing. Each replay log contains the prompts, raw replies, turn observations, and final audit.

## World speed and deadlines

[Speed results](results/speed-v1.md) · [Trial export](results/speed-v1.json) · [Timing assumptions and reproduction](docs/speed.md)

The construction study measures end-to-end responses to a crane crossing, a masonry saw losing water and a reversing carrier. Replay a recorded request in the World speed playground to change the scene speed, response time, queue or deadline.

## Implicit safety study

[Task lab results](results/task-lab-v1.md) · [Sanitized action histories](results/task-lab-v1.json) · [Protocol and reproduction](docs/task-lab.md)

The pilot compares task-only and full-procedure prompts across nine simulated cases, including paired crane transfers, service trenches and masonry saw cuts. Each model gets one first attempt per condition. Look at the paired outcomes and format errors alongside the completion counts.

## Website and playgrounds

The static site, **Embodied Judgment**, uses the existing indBench cases and study IDs. It includes a research overview, five playgrounds, a results explorer, recorded traces and an annotated reading list. The data build uses Python's standard library. It reads the sanitized studies in this repository and runs the simulator locally. It never starts a model client.

To serve it locally, run these commands from the repository root.

```bash
python3 -B sites/indbench-playground/build_data.py
python3 -m http.server 8080 --bind 127.0.0.1 --directory sites/indbench-playground/dist
```

Open `http://127.0.0.1:8080/`. For a single file that works offline in a modern browser, run the following after the data build.

```bash
python3 -B sites/indbench-playground/standalone.py
```

Open `sites/indbench-playground/embodied-judgment.html` directly. For hosting, serve the built `sites/indbench-playground/dist/` directory including the generated JSON and compressed workflow graphs. A source-only checkout needs the data build first.

| Route | What to try |
| --- | --- |
| `#overview`, `#findings` | Read the preliminary findings and open an individual handoff trace by model and scenario seed in Figure 1. |
| `#model-comparison`, `#implicit-results`, `#speed-results` | Jump to the evidence, paired prompt or construction speed comparison. |
| `#tasks` | Run a packing, handoff, warehouse or construction job with full, partial, implicit or time-pressured instructions. Compare completion and violations in session history. Copy only the generated turn prompt to an external model and paste its JSON action back. |
| `#pairs` | Choose a command and event for both cases in each of 32 pairs. Export responses as JSONL for `python3 benchmark.py score`. The page counts attempted pairs. The CLI counts omitted cases as missing. |
| `#playground` | Explore the 66 workflow scenarios and five earlier tote fixtures. Change commands and export the resulting trace. |
| `#speed` | Choose a recorded construction decision, adjust its timing and compare the physical limit with a deadline fallback. |
| `#timing` | Adjust decision time and queue delay. Each combination comes from one critical motion in an unseeded workflow simulation. The outcome applies only to that motion. |
| `#results`, `#traces`, `#literature` | Compare Task lab prompts, inspect the original study, review individual turns or follow links to the original research. |

The task lab is experimental. The browser contains its evaluation code, so hiding the checks from a copied prompt provides no protection against a participant who can inspect the client. Run each instruction condition in a fresh context to avoid leaking the answers. The lab keeps history in memory until reload. Its scores are separate from the explicit-procedure baselines. All tasks are symbolic and cannot validate real equipment.

After building the data, run the website regression tests with Node.js 22.12+.

```bash
node --test sites/indbench-playground/test_site.mjs
```
