# indBench

Use Python 3.10 or newer.

## Live monitor

```bash
python3 monitor.py
```

Open `http://127.0.0.1:8788/`. The monitor waits for run logs. If you use a custom log location, pass the same `--run-dir PATH` to the monitor and runner.

## Verify the harness

```bash
python3 benchmark.py verify
python3 -m unittest test_monitor test_replay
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
python3 replay.py run timed-while-queued --backend reference
python3 replay.py run timed-during-inference --backend reference --inference-ms 110 --queue-ms 80
python3 protocol_verify.py ssm evidence.json
python3 protocol_verify.py clock-order timestamps.json
python3 -m unittest test_protocol_verify test_replay test_monitor
```
