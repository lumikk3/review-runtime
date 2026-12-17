"""最小 one-shot 对比实现的纯函数测试。"""

from benchmarks.naive_review import build_payload, extract_json


def test_extract_json_accepts_fenced_output() -> None:
    payload = extract_json('```json\n{"findings": []}\n```')

    assert payload == {"findings": []}


def test_extract_json_rejects_missing_findings() -> None:
    try:
        extract_json('{"items": []}')
    except ValueError as exc:
        assert "findings" in str(exc)
    else:
        raise AssertionError("缺少 findings 时应报错")


def test_payload_is_single_shot_and_has_no_tools() -> None:
    payload = build_payload("diff", "demo-model")

    assert payload["model"] == "demo-model"
    assert "tools" not in payload
    assert len(payload["messages"]) == 2
    assert payload["temperature"] == 0