"""校验重试路径：同一个参数字典要能同时喂给 validate 和 normalize_parsed。

重试成功后会调用 ``normalize_parsed(stage, previous_obj, **validate_kwargs)``
做作弊检测；只要参数字典里有一个两侧不共有的键，就会抛 TypeError。
"""
from __future__ import annotations

from pa_agent.ai.json_validator import JsonValidator


def _shared_kwargs() -> dict:
    return {
        "decision_stance": "balanced",
        "kline_frame": None,
        "stage1_json": None,
        "incremental_new_bar_count": 0,
        "incremental_previous_stage1": None,
        "skip_next_bar": True,
        "previous_record": None,
        "structure_flip_cooldown_bars": 3,
        "relaxed": False,
        "lite_contract": False,
    }


def test_normalize_parsed_accepts_validate_kwargs() -> None:
    validator = JsonValidator()
    obj = {
        "gate_result": "wait",
        "decision": None,
        "detected_patterns": [],
        "climax_risk": "none",
        "stage1_diagnosis": {},
    }
    out = validator.normalize_parsed("stage1", obj, **_shared_kwargs())
    assert isinstance(out, dict)
    assert "gate_result" in out


def test_relaxed_and_lite_contract_are_accepted_individually() -> None:
    validator = JsonValidator()
    obj = {"gate_result": "wait", "decision": None}
    assert validator.normalize_parsed("stage1", obj, relaxed=True) is not None
    assert validator.normalize_parsed("stage1", obj, lite_contract=True) is not None
