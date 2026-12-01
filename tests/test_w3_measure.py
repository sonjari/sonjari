import runpy
from pathlib import Path


def test_positive_negative_control_and_paired_metrics():
    score = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "measure_delegation_hook.py"))["report"]
    def run(hints, done, tokens, *, after_hint=0):
        return dict(hints=hints, completed=done, completed_after_hint=after_hint, input_tokens=tokens, cache_creation_input_tokens=8,
                    cache_read_input_tokens=20, success=True, seconds=1.25)
    pairs = [dict(task=str(i), kind=kind, order="AB" if i % 2 == 0 else "BA",
                  on=run(int(kind == "research"), int(kind == "research"), 70, after_hint=int(kind == "research")), off=run(0, 0, 90),
                  muted=run(0, 0, 70)) for i, kind in enumerate(["research"]*5 + ["localhost", "single"])]
    data = dict(restored=True, pairs=pairs)
    ok, text = score(data)
    assert ok and "20" in text and "70" in text and "1.25" in text
    # Same hints, completions, and token savings; every handoff started before the hint.
    for p in pairs:
        p["on"]["completed_after_hint"] = 0
    assert not score(data)[0]
    for p in pairs:
        p["on"] = p["muted"].copy()
    assert not score(data)[0]
    pairs[0]["on"] = run(1, 0, 70)
    pairs[1]["on"] = run(0, 1, 70)
    assert not score(data)[0]
    pairs[0]["on"] = run(1, 1, 70, after_hint=1)
    assert score(data)[0]
    pairs[0]["muted"] = run(0, 1, 70)
    assert not score(data)[0]


def test_cli_returns_utf8_table_for_failed_gate(tmp_path, monkeypatch):
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[1] / "scripts" / "measure_delegation_hook.py"
    data = tmp_path / "results.json"
    data.write_text('{"restored":true,"pairs":[]}', encoding="utf-8")
    monkeypatch.setenv("PYTHONIOENCODING", "cp949")
    done = subprocess.run([sys.executable, str(script), str(data)], capture_output=True)
    assert done.returncode == 1 and not done.stderr
    assert "FAIL" in done.stdout.decode("utf-8")

