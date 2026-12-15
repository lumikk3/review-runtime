from __future__ import annotations

import json
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

from review_runtime.dashboard.bundle import build_bundle, write_bundle
from review_runtime.dashboard.server import DashboardHandler, main


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_root(tmp_path):
    root = tmp_path / "demo"
    trace = {
        "type": "trace_event",
        "event": {
            "run_id": "review-secret-d",
            "step": 1,
            "role": "orchestrator",
            "phase": "ACT",
            "input_tokens": 10,
            "output_tokens": 5,
            "tool": "parse_diff",
            "args_hash": "abc123",
            "result_size": 42,
            "latency_ms": 12.5,
            "error_code": None,
            "budget_level": "normal",
            "context_watermark": 0.2,
        },
    }
    checkpoint = {
        "type": "checkpoint",
        "run_id": "review-secret-d",
        "state": {"step": 1, "stop_reason": "completed", "phase": "FINISH"},
        "board": {
            "hunks": [],
            "findings": [],
            "verdicts": [],
            "decisions": ["budget_level:normal"],
            "conflicts": [],
        },
    }
    _write(
        root / ".review_data" / "traces" / "review-secret-d.jsonl",
        json.dumps(trace) + "\n" + json.dumps(checkpoint) + "\n",
    )
    report = {
        "run_id": "review-secret-d",
        "group": "D",
        "stop_reason": "completed",
        "findings": [{
            "id": "f1",
            "file": "app.py",
            "line_start": 1,
            "severity": "major",
            "evidence": "token=sk-ABCDEFGHIJKLMNOP1234",
            "suggestion": "curl -H 'Authorization: Bearer abcdef1234567890'",
        }],
        "verdicts": [],
        "conflicts": [],
        "metrics": {"steps": 1, "cumulative_tokens": 15},
    }
    _write(root / "reports" / "review-secret-d.json", json.dumps(report))
    _write(root / "reports" / "experiments.json", json.dumps({
        "group_summaries": {"D": {"recall": 1.0, "false_positive_rate": 0.0}},
        "runs": [],
    }))
    _write(root / "reports" / "faults.csv",
           "fault_key,injected,expected,actual,recovery_rate\n"
           "line_drift,true,ok,ok,1.0\n")
    _write(root / ".review_data" / "audit.jsonl",
           json.dumps({"action": "tool_dispatch", "decision": "denied"}) + "\n")
    _write(root / ".review_data" / "context.jsonl",
           json.dumps({"action": "soft_summarize", "affected": 1}) + "\n")
    return root


def test_build_bundle_parses_and_redacts(tmp_path):
    root = _make_root(tmp_path)
    bundle = build_bundle([root])

    assert len(bundle["runs"]) == 1
    run = bundle["runs"][0]
    assert run["id"] == "review-secret-d"
    assert run["group"] == "D"
    assert run["summary"]["steps"] == 1
    assert run["summary"]["findings"] == 1
    assert run["series"][0]["tool"] == "parse_diff"
    assert run["checkpoints"][0]["decisions"] == ["budget_level:normal"]

    assert len(bundle["experiments"]) == 1
    assert bundle["experiments"][0]["data"]["group_summaries"]["D"]["recall"] == 1.0
    assert bundle["faults"][0]["rows"][0]["fault_key"] == "line_drift"
    assert bundle["audit"][0]["decision"] == "denied"
    assert bundle["context_events"][0]["action"] == "soft_summarize"

    serialized = json.dumps(bundle, ensure_ascii=False)
    assert "ABCDEFGHIJKLMNOP1234" not in serialized
    assert "abcdef1234567890" not in serialized
    assert "REDACTED" in serialized


def test_write_bundle_emits_file_js(tmp_path):
    root = _make_root(tmp_path)
    out = tmp_path / "site" / "bundle.json"
    write_bundle([root], out)

    assert out.exists()
    js = out.with_suffix(".js").read_text(encoding="utf-8")
    assert js.startswith("window.REVIEW_BUNDLE = ")
    assert "review-secret-d" in js


def test_export_cli_can_emit_openable_site(tmp_path):
    root = _make_root(tmp_path)
    out = tmp_path / "site" / "bundle.json"

    main([
        "export", "--root", str(root), "--out", str(out), "--copy-assets",
    ])

    assert (out.parent / "index.html").exists()
    assert (out.parent / "styles.css").exists()
    assert (out.parent / "app.js").exists()
    assert (out.parent / "bundle.js").exists()


def test_dashboard_api_health(tmp_path):
    root = _make_root(tmp_path)
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    handler = partial(DashboardHandler, web_dir=web_dir)
    DashboardHandler.roots = [root]
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urlopen(base + "/api/health", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        assert health["ok"] is True

        with urlopen(base + "/api/bundle", timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert len(payload["runs"]) == 1

        with urlopen(base + "/", timeout=5) as resp:
            assert b"<html>" in resp.read()
    finally:
        server.shutdown()
        server.server_close()
