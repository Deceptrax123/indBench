# Decision making in the Physical World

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

## Open the Playground locally

```bash
python3 -B sites/indbench-playground/build_data.py
python3 -m http.server 8080 --bind 127.0.0.1 --directory sites/indbench-playground/dist
```

Open `http://127.0.0.1:8080/`. The build reads the sanitized results included in the repository.
