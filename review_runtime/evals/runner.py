from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import shutil
from dataclasses import asdict
from pathlib import Path
from typing import Any

import review_runtime.tools  # noqa: F401
from review_runtime.aggregation.report import write_report
from review_runtime.config import GROUP_CONFIGS, PROMPT_VERSION, Config
from review_runtime.evals.metrics import (
    SAMPLE_WARNING,
    attach_run_snapshot,
    compute_metrics,
    load_cases,
    resolve_diff,
)
from review_runtime.evals.pricing import load_pricing
from review_runtime.llm import LLMClient, LLMResponse, create_client, infer_role
from review_runtime.models import Finding, Message, ReviewReport
from review_runtime.runtime.loop import _run_id, run_review
from review_runtime.runtime.trace import TraceWriter
from review_runtime.tools.findings import _finding_id

REPLAY_FIXTURE = Path(__file__).with_name("fixtures") / "sample_replays.json"


def _cache_key(messages: list[Message], tools: list[dict]) -> str:
    payload = json.dumps({
        "messages": [asdict(message) for message in messages],
        "tools": tools,
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class DiskCachingClient:
    def __init__(self, client: LLMClient, cache_dir: str | Path) -> None:
        self.client = client
        self.cache_dir = Path(cache_dir)
        self.model = getattr(client, "model", None)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def wrap(self, client: LLMClient) -> DiskCachingClient:
        return DiskCachingClient(client, self.cache_dir)

    async def generate(self, messages: list[Message],
                       tools: list[dict]) -> LLMResponse:
        path = self.cache_dir / f"{_cache_key(messages, tools)}.json"
        if path.is_file():
            return LLMResponse(**json.loads(path.read_text(encoding="utf-8")))
        response = await self.client.generate(messages, tools)
        path.write_text(
            json.dumps(asdict(response), ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
        return response


class FixtureReplayClient:
    def __init__(self, case: dict, group: str, diff: str, run_id: str) -> None:
        self.case = case
        self.group = group
        self.diff = diff
        self.run_id = run_id
        self.positions: dict[str, int] = {}

    @staticmethod
    def _role(messages: list[Message], tools: list[dict]) -> str:
        return infer_role(messages, tools)

    def _render(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: self._render(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._render(item) for item in value]
        if isinstance(value, str):
            return (
                value.replace("${run_id}", self.run_id)
                .replace("${group}", self.group)
                .replace("${diff}", self.diff)
            )
        return value

    def _compact_response(self, role: str,
                          messages: list[Message]) -> LLMResponse:
        if role == "verifier":
            finding = json.loads(messages[1].content)["finding"]
            return LLMResponse(
                None,
                [{"name": "verify_finding", "args": {"finding_id": finding["id"]}}],
                10, 4,
            )
        if role == "orchestrator":
            position = self.positions.get(role, 0)
            self.positions[role] = position + 1
            if position == 0:
                return LLMResponse(
                    None,
                    [{"name": "parse_diff", "args": {"diff": self.diff}}],
                    20, 5,
                )
            if GROUP_CONFIGS[self.group]["multi_role"]:
                raise IndexError(f"样例回放耗尽：case group={self.group} role={role}")
            findings = []
            for item in self.case["findings"]:
                values = dict(item)
                values.update({
                    "id": _finding_id(
                        "orchestrator", item["file"], item["line_start"],
                        item["line_end"], item["category"],
                    ),
                    "author_role": "orchestrator",
                    "step": 2,
                })
                findings.append(Finding(**values))
            report = ReviewReport(
                run_id=self.run_id, group=self.group, findings=findings,
                verdicts=[], conflicts=[], stop_reason="completed", metrics={},
            )
            return LLMResponse(report.model_dump_json(), [], 30, 40)
        calls = []
        for item in self.case["findings"]:
            if item["author_role"] != role:
                continue
            args = dict(item)
            args["step"] = 1
            calls.append({"name": "emit_finding", "args": args})
        content = None if calls else "未发现具备代码证据的问题。"
        return LLMResponse(content, calls, 14, 8)

    def _sequence(self, role: str) -> list[dict]:
        if not GROUP_CONFIGS[self.group]["multi_role"]:
            sequence = list(self.case["single"])
            if self.group == "C":
                rounds = int(GROUP_CONFIGS[self.group]["self_review_rounds"] or 0)
                sequence.extend([self.case["single"][-1]] * rounds)
            return sequence
        if role == "orchestrator":
            return self.case["single"][:1]
        return self.case["roles"].get(role, [])

    async def generate(self, messages: list[Message],
                       tools: list[dict]) -> LLMResponse:
        role = self._role(messages, tools)
        if "findings" in self.case:
            return self._compact_response(role, messages)
        sequence = self._sequence(role)
        position = self.positions.get(role, 0)
        if position >= len(sequence):
            raise IndexError(
                f"样例回放耗尽：case group={self.group} role={role} call={position}"
            )
        payload = self._render(sequence[position])
        response = LLMResponse(**payload)
        self.positions[role] = position + 1
        return response


def _write_run_reports(report: ReviewReport, out: Path) -> None:
    write_report(report, out)


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _average(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _group_summaries(runs: list[dict]) -> dict[str, dict[str, Any]]:
    summaries: dict[str, dict[str, Any]] = {}
    resource_keys = (
        "hallucinated_findings",
        "context_peak_tokens",
        "cumulative_tokens",
        "cost_usd",
        "latency_p95_ms",
        "stuck_or_overflow_events",
    )
    for group in GROUP_CONFIGS:
        group_runs = [run for run in runs if run["group"] == group]
        selected = [run["metrics"] for run in group_runs]
        if not selected:
            continue

        positive = [m for m in selected if m.get("label_count", 0) > 0]
        negative = [
            run["metrics"] for run in group_runs
            if run.get("is_negative") is True
            or (
                run.get("is_negative") is None
                and run["metrics"].get("label_count", 0) == 0
            )
        ]
        label_count = sum(m.get("label_count", 0) for m in selected)
        matched = sum(m.get("matched_label_count", 0) for m in selected)
        findings = sum(m.get("finding_count", 0) for m in selected)
        valid = sum(m.get("valid_finding_count", 0) for m in selected)
        line_accurate = sum(m.get("line_accurate_count", 0) for m in selected)
        false_positives = sum(m.get("false_positive_count", 0) for m in selected)
        negative_accuracy = [
            m["negative_case_accuracy"]
            for m in negative
            if m.get("negative_case_accuracy") is not None
        ]

        summary: dict[str, Any] = {
            "metric_schema_version": 2,
            "recall": _ratio(matched, label_count),
            "precision": _ratio(valid, findings),
            "false_positive_rate": _ratio(false_positives, findings) or 0.0,
            "negative_case_accuracy": _average(negative_accuracy),
            "line_accuracy": _ratio(line_accurate, findings),
            "positive_cases": len(positive),
            "negative_cases": len(negative),
            "label_count": label_count,
            "matched_label_count": matched,
            "finding_count": findings,
            "valid_finding_count": valid,
            "line_accurate_count": line_accurate,
            "false_positive_count": false_positives,
        }
        for key in resource_keys:
            values = [
                float(m[key]) for m in selected
                if m.get(key) is not None
            ]
            summary[key] = _average(values) if values else None
        summaries[group] = summary
    return summaries


def run_experiments(groups: tuple[str, ...], dataset: str | None,
                    out: str | Path = "reports/",
                    trace_dir: str | Path = "traces/",
                    resume: bool = False,
                    pricing_path: str | Path | None = None) -> dict:
    cases, dataset_path, is_sample = load_cases(dataset)
    pricing = load_pricing(pricing_path)
    output = Path(out)
    traces = Path(trace_dir)
    output.mkdir(parents=True, exist_ok=True)
    traces.mkdir(parents=True, exist_ok=True)
    replays = (
        json.loads(REPLAY_FIXTURE.read_text(encoding="utf-8"))
        if is_sample else {"cases": {}}
    )
    runs = []

    for case in cases:
        diff = resolve_diff(case["diff_path"], dataset_path).read_text(encoding="utf-8")
        for group in groups:
            run_id = _run_id(diff, group)
            trace_path = traces / f"{run_id}.jsonl"
            data_dir = output / ".data" / run_id
            fresh = is_sample or not resume
            if fresh:
                # 真实数据集默认不继承旧 trace：改了 prompt/工具/模型后
                # run_id 不变，静默复用旧结果会让 experiments.json 失真。
                trace_path.unlink(missing_ok=True)
                data_dir.mkdir(parents=True, exist_ok=True)
                for filename in ("content.sqlite3", "trace_index.sqlite3"):
                    (data_dir / filename).unlink(missing_ok=True)
                # LLM 磁盘缓存键只含 messages+tools，不包含模型名；换模型
                # 后必须清掉，否则会继续用旧模型响应。
                shutil.rmtree(data_dir / "llm_cache", ignore_errors=True)
            trace = TraceWriter(data_dir=data_dir, trace_dir=traces)
            if is_sample:
                base_client: LLMClient = FixtureReplayClient(
                    replays["cases"][case["case_id"]], group, diff, run_id
                )
            else:
                base_client = create_client(
                    run_id, data_dir=data_dir, trace_dir=traces
                )
            client = DiskCachingClient(base_client, data_dir / "llm_cache")
            group_config = GROUP_CONFIGS[group]
            report = asyncio.run(
                run_review(
                    diff,
                    Config(
                        group=group,
                        precision_mode=(
                            bool(group_config.get("precision_mode"))
                            and not is_sample
                        ),
                        test_auditor=(
                            bool(group_config.get("test_auditor"))
                            and not is_sample
                        ),
                    ),
                    client,
                    trace,
                )
            )
            events = trace.events(run_id)
            state, board = trace.resume(run_id)
            attach_run_snapshot(
                events, state, board, report.findings, report.verdicts
            )
            metrics = compute_metrics(
                events,
                case["labels"],
                bool(case.get("is_negative", len(case["labels"]) == 0)),
                pricing=pricing,
            )
            _write_run_reports(report, output)
            runs.append({
                "case_id": case["case_id"],
                "group": group,
                "run_id": run_id,
                "trace": str(trace_path),
                "is_negative": bool(
                    case.get("is_negative", len(case["labels"]) == 0)
                ),
                "metrics": metrics,
            })

    result = {
        "warning": SAMPLE_WARNING if is_sample else "使用者提供的数据集",
        "evaluation_mode": (
            "deterministic_replay" if is_sample else "live_labeled"
        ),
        "is_real_model": not is_sample,
        "metric_schema_version": 2,
        "prompt_version": PROMPT_VERSION,
        "dataset": str(dataset_path),
        "pricing": {
            "model": pricing.model,
            "input_usd_per_million": pricing.input_usd_per_million,
            "output_usd_per_million": pricing.output_usd_per_million,
            "known": pricing.known,
            "source": pricing.source,
        },
        "group_configs": GROUP_CONFIGS,
        "runs": runs,
        "group_summaries": _group_summaries(runs),
    }
    (output / "experiments.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="运行 A/B/C/D/Dprime 对照实验（Dprecision 可选）"
    )
    parser.add_argument("--groups", default="A,B,C,D,Dprime")
    parser.add_argument("--dataset")
    parser.add_argument("--out", default="reports/")
    parser.add_argument("--trace-dir", default="traces/")
    parser.add_argument(
        "--resume", action="store_true",
        help="复用已有 trace/内容库（默认每次重新跑，避免静默复用旧结果）",
    )
    parser.add_argument("--pricing", help="价格配置 YAML")
    args = parser.parse_args()
    groups = tuple(item.strip() for item in args.groups.split(",") if item.strip())
    unknown = set(groups) - set(GROUP_CONFIGS)
    if not groups or unknown or len(set(groups)) != len(groups):
        parser.error(f"groups 必须是不重复的实验组名称，收到：{args.groups}")
    result = run_experiments(
        groups, args.dataset, args.out, args.trace_dir, resume=args.resume,
        pricing_path=args.pricing,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
