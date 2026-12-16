from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from review_runtime.models import (
    Blackboard,
    Finding,
    Hunk,
    Phase,
    RunState,
    TraceEvent,
    Verdict,
)

if TYPE_CHECKING:
    from review_runtime.llm import LLMResponse


class TraceWriter:
    def __init__(self, data_dir: str | Path | None = None,
                 trace_dir: str | Path | None = None) -> None:
        if data_dir is None and trace_dir is not None:
            data_dir = Path(trace_dir).parent
        if data_dir is None:
            data_dir = Path(os.getenv("REVIEW_DATA_DIR", "./.review_data"))
        self.data_dir = Path(data_dir)
        self.trace_dir = Path(trace_dir) if trace_dir else self.data_dir / "traces"
        self.db_path = self.data_dir / "trace_index.sqlite3"
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS trace_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    step INTEGER NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_trace_events_run "
                "ON trace_events (run_id, step)"
            )

    def _path(self, run_id: str) -> Path:
        path = self.trace_dir / f"{run_id}.jsonl"
        if path.exists():
            return path
        fixture = (
            Path(__file__).resolve().parents[1]
            / "evals" / "fixtures" / f"trace_{run_id}.jsonl"
        )
        if fixture.exists():
            return fixture
        raise FileNotFoundError(f"No trace found for run_id={run_id!r}")

    def _append(self, record: dict[str, Any]) -> None:
        run_id = record.get("run_id") or record.get("event", {}).get("run_id")
        path = self.trace_dir / f"{run_id}.jsonl"
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        with self._lock, path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")

    def _records(self, run_id: str) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        with self._path(run_id).open("r", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    # 进程被中断时最后一行可能只写了一半；跳过坏行，
                    # 从之前的 checkpoint 恢复，而不是让整次恢复崩掉。
                    continue
        return records

    def _index_event(self, event: TraceEvent, payload: str) -> None:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                "INSERT INTO trace_events (run_id, step, payload) VALUES (?, ?, ?)",
                (event.run_id, event.step, payload),
            )

    def emit(self, event: TraceEvent) -> None:
        event_data = asdict(event)
        record = {"type": "trace_event", "event": event_data}
        self._append(record)
        self._index_event(
            event, json.dumps(event_data, ensure_ascii=False, sort_keys=True)
        )

    def record_response(self, run_id: str, step: int, role: str,
                        response: LLMResponse) -> None:
        self._append({
            "type": "llm_response",
            "run_id": run_id,
            "step": step,
            "role": role,
            "response": asdict(response),
        })

    def checkpoint(self, state: RunState, board: Blackboard) -> None:
        board_data = {
            "hunks": [asdict(hunk) for hunk in board.hunks],
            "findings": [finding.model_dump(mode="json")
                         for finding in board.findings],
            "verdicts": [verdict.model_dump(mode="json")
                         for verdict in board.verdicts],
            "decisions": board.decisions,
            "conflicts": board.conflicts,
        }
        self._append({
            "type": "checkpoint",
            "run_id": state.run_id,
            "state": asdict(state),
            "board": board_data,
        })

    def events(self, run_id: str) -> list[TraceEvent]:
        return [
            TraceEvent(**record["event"])
            for record in self._records(run_id)
            if record.get("type") == "trace_event"
            and record["event"].get("run_id") == run_id
        ]

    def responses(self, run_id: str) -> list[LLMResponse]:
        from review_runtime.llm import LLMResponse

        records = [
            (position, record)
            for position, record in enumerate(self._records(run_id))
            if record.get("type") == "llm_response"
            and record.get("run_id") == run_id
        ]
        records.sort(key=lambda item: (item[1]["step"], item[0]))
        return [LLMResponse(**record["response"]) for _, record in records]

    def responses_by_role(self, run_id: str) -> dict[str, list[LLMResponse]]:
        """按记录顺序返回每个角色的响应队列，用于多角色回放。

        多角色（D/Dprime）中每个角色的 step 都从 1 开始，按全局 step
        排序会把不同角色的响应交错；ReplayClient 需要按 role 分别消费。
        """
        from review_runtime.llm import LLMResponse

        queues: dict[str, list[LLMResponse]] = {}
        for record in self._records(run_id):
            if record.get("type") != "llm_response":
                continue
            if record.get("run_id") != run_id:
                continue
            role = record.get("role") or "orchestrator"
            queues.setdefault(role, []).append(
                LLMResponse(**record["response"])
            )
        return queues

    def resume(self, run_id: str) -> tuple[RunState, Blackboard]:
        checkpoints = [
            record for record in self._records(run_id)
            if record.get("type") == "checkpoint"
            and record.get("run_id") == run_id
        ]
        if not checkpoints:
            events = self.events(run_id)
            if not events:
                raise ValueError(f"Trace {run_id!r} has no state or events")
            latest = events[-1]
            state = RunState(
                run_id=run_id,
                phase=cast(Phase, latest.phase),
                step=max(event.step for event in events),
                used_tokens=sum(
                    event.input_tokens + event.output_tokens for event in events
                ),
                context_peak=max(
                    round(event.context_watermark * 32_000) for event in events
                ),
            )
            return state, Blackboard()

        checkpoint = checkpoints[-1]
        state = RunState(**checkpoint["state"])
        board_data = checkpoint["board"]
        board = Blackboard(
            hunks=[Hunk(**hunk) for hunk in board_data["hunks"]],
            findings=[Finding(**finding) for finding in board_data["findings"]],
            verdicts=[Verdict(**verdict) for verdict in board_data["verdicts"]],
            decisions=board_data["decisions"],
            conflicts=board_data["conflicts"],
        )
        return state, board

    def rebuild_index(self) -> None:
        rows = []
        for path in sorted(self.trace_dir.glob("*.jsonl")):
            with path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if record.get("type") != "trace_event":
                        continue
                    event = record["event"]
                    payload = json.dumps(
                        event, ensure_ascii=False, sort_keys=True
                    )
                    rows.append((event["run_id"], event["step"], payload))
        with self._lock, closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("DELETE FROM trace_events")
            connection.executemany(
                "INSERT INTO trace_events (run_id, step, payload) VALUES (?, ?, ?)",
                rows,
            )
