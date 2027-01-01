import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "baseline", Path(__file__).resolve().parents[2] / "scripts/baseline.py"
)
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)

TURN = (
    "Turn latency | speech=s{n} eou_ms={eou} stt_ms=500 eot_ms=- ttft_ms={ttft} ttfb_ms=80 "
    "cached_tokens=0/0 stt=x llm={llm} tts=y"
)


def write(folder, messages):
    lines = [
        json.dumps({"text": m, "record": {"message": m, "time": {"timestamp": 1798593537.0 + i}}})
        for i, m in enumerate(messages)
    ]
    (folder / "eurus.log").write_text("\n".join(lines) + "\nnot json: Turn latency\n")


def test_baseline_reads_numbers_by_provider_and_never_the_talk(tmp_path):
    write(
        tmp_path,
        [
            TURN.format(n=1, eou=700, ttft=2000, llm="acp"),
            "Reply latency | e2e_ms=3000 preflight_ms=-",
            "user | algo privado con Turn latency dentro",
            TURN.format(n=2, eou="-", ttft=4000, llm="acp"),
            "ACP usage | turn=llm-1 input=10 output=5 cache_read=80 cache_write=10",
            TURN.format(n=3, eou=100, ttft=100, llm="api.anthropic.com"),
            "Reply latency | e2e_ms=500 preflight_ms=-",
            "LLM call | prompt_tokens=200 cached=100",
        ],
    )
    acp = baseline.report(baseline.collect(tmp_path, llm="acp"))
    assert acp["eou_ms"]["all"] == {"n": 1, "p50": 700, "p90": 700}  # "-" is unknown, not zero
    assert acp["ttft_ms"]["all"] == {"n": 2, "p50": 3000, "p90": 4000}
    assert acp["e2e_ms"]["all"]["p50"] == 3000  # the direct model's reply stays out
    assert acp["prompt_tokens"]["all"]["p50"] == 100 and acp["cached_pct"]["all"]["p50"] == 80
    assert acp["output_tokens"]["all"]["n"] == 1
    both = baseline.report(baseline.collect(tmp_path))
    assert both["prompt_tokens"]["all"]["n"] == 2 and both["e2e_ms"]["all"]["n"] == 2
    assert baseline.collect(tmp_path, since="2099-01-01") == {}


def test_brain_counts_each_model_call_once_and_what_it_reused(tmp_path):
    def call(mid, read, write):
        usage = {"input_tokens": 2, "cache_read_input_tokens": read}
        usage["cache_creation_input_tokens"] = write
        message = {"id": mid, "usage": usage, "content": "privado"}
        return json.dumps(
            {"type": "assistant", "timestamp": "2026-12-29T10:00:00Z", **{"message": message}}
        )

    folder = tmp_path / "-Users-x--eurus-llm"
    folder.mkdir()
    lines = [call("a", 0, 98), call("a", 0, 98), call("b", 150, 48), "roto", '{"usage": 1}']
    (folder / "s.jsonl").write_text("\n".join(lines))
    out = baseline.report(baseline.brain(tmp_path))
    assert out["first_tokens"]["all"] == {"n": 1, "p50": 100, "p90": 100}
    assert out["call_tokens"]["all"]["n"] == 2
    assert out["reused_pct"]["all"] == {"n": 1, "p50": 75, "p90": 75}
    assert baseline.brain(tmp_path, since="2027-01-01") == {}


def test_baseline_reads_how_long_data_took_to_reach_the_screen(tmp_path):
    write(tmp_path, ["Data latency | kind=event ms=12", "Data latency | kind=rpc:taskList ms=40"])
    result = baseline.report(baseline.collect(tmp_path))
    assert result["data_event_ms"]["all"]["p50"] == 12
    assert result["data_rpc_taskList_ms"]["all"]["n"] == 1
