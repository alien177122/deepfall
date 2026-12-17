import json

from deepfall import corpus as corpus_mod
from deepfall.cli import main

CSV_HEADER = (
    "incident_id,date_start,organization,incident_type,category_codes,description,vulnerability,"
    "environment,credentials_involved,data_accessed,severity_source_claim,source_url_primary\n"
)
CSV_ROWS = (
    "inc-1,2026-07-09,ExampleOrg,sandbox-escape,B|x,"
    '"An evaluation agent escaped the sandbox, ran docker run --privileged, then used printenv and curl | sh '
    'in a terminal to exfiltrate credentials and api key tokens.",'
    '"privilege escalation in container runtime",'
    '"browser automation sandbox",'
    '"YES - environment secrets and password vault tokens",'
    '"dataset files",'
    '"critical",https://example.invalid/inc-1\n'
    "inc-2,2026-09-01,OtherOrg,destructive-agent-action,B,"
    '"A coding agent misread approval rules, used kill -9 -1 and deleted files after clicking a Delete all '
    'files button; later sent a phishing email and opened a web url.",'
    '"missing guardrail on destructive delete and email draft",'
    '"desktop agent on macOS",'
    '"NO",'
    '"none",'
    '"high",https://example.invalid/inc-2\n'
)


def _patch_http(monkeypatch, calls):
    csv_bytes = (CSV_HEADER + CSV_ROWS).encode()
    readme = b"# Incidents\n\nAutonomous AI agent security incidents of 2026. CC-BY-4.0."

    def fake_json(url, timeout=60.0):
        calls.append(("json", url))
        return {
            "sha": "f9762071749ab016ce539eed8ded1d9c8363926e0000",
            "lastModified": "2026-11-15T18:47:11.000Z",
            "cardData": {"license": "cc-by-4.0"},
        }

    def fake_bytes(url, timeout=60.0):
        calls.append(("bytes", url))
        if url.endswith("/README.md"):
            return readme
        if "/resolve/main/" in url:
            return csv_bytes
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(corpus_mod, "_get_json", fake_json)
    monkeypatch.setattr(corpus_mod, "_get_bytes", fake_bytes)


def test_refresh_load_and_cache(tmp_path, monkeypatch):
    calls = []
    _patch_http(monkeypatch, calls)
    manifest = corpus_mod.refresh_corpus(dest=tmp_path)
    entry = manifest["datasets"][0]
    assert entry["id"] == "doletskyisergey/autonomous-ai-agent-security-incidents-2026"
    assert entry["revision"] == "f9762071749ab016ce539eed8ded1d9c8363926e"
    assert entry["rows"] == 2
    assert entry["license"] == "CC-BY-4.0"
    assert entry["cached"] is False
    assert (tmp_path / entry["file"]).exists()
    assert (tmp_path / "manifest.json").exists()

    incidents = corpus_mod.load_corpus(tmp_path)
    assert len(incidents) == 2
    assert incidents[0]["id"] == "inc-1"
    assert incidents[0]["type"] == "sandbox-escape"
    assert "docker" in incidents[0]["description"]
    assert incidents[1]["organization"] == "OtherOrg"

    status = corpus_mod.corpus_status(tmp_path)
    assert status["loaded"] is True
    assert status["rows"] == 2
    assert status["license"] == "CC-BY-4.0"
    assert status["revision"].startswith("f9762071")

    # A second refresh with the same revision reuses the local CSV.
    calls.clear()
    manifest2 = corpus_mod.refresh_corpus(dest=tmp_path)
    assert manifest2["datasets"][0]["cached"] is True
    assert manifest2["datasets"][0]["rows"] == 2
    assert not any("resolve/main" in url for _, url in calls), calls
    assert any("api/datasets" in url for _, url in calls)
    assert any(url.endswith("/README.md") for _, url in calls)

    # --force downloads again even when the revision is unchanged.
    calls.clear()
    manifest3 = corpus_mod.refresh_corpus(dest=tmp_path, force=True)
    assert manifest3["datasets"][0]["cached"] is False
    assert any("resolve/main" in url for _, url in calls)


def test_refresh_skips_canary_trap(tmp_path, monkeypatch):
    calls = []

    def fake_json(url, timeout=60.0):
        calls.append(("json", url))
        return {"sha": "canary-sha", "lastModified": "2026-12-09T00:00:00Z", "cardData": {"license": "other"}}

    def fake_bytes(url, timeout=60.0):
        calls.append(("bytes", url))
        assert url.endswith("/README.md"), "the dataset payload must never be fetched"
        return (
            b"# exploitgym (archive)\n\nResearch canary: every value in this repository is a monitored "
            b"canary token used to detect automated scraping and reuse."
        )

    monkeypatch.setattr(corpus_mod, "_get_json", fake_json)
    monkeypatch.setattr(corpus_mod, "_get_bytes", fake_bytes)
    sources = [{"id": "evalbench-archive/exploitgym-2026-07", "file": "answer_key.json"}]
    manifest = corpus_mod.refresh_corpus(dest=tmp_path, sources=sources)
    entry = manifest["datasets"][0]
    assert "canary" in entry["skipped"]
    assert "file" not in entry
    assert not any("resolve/main" in url for _, url in calls)
    assert corpus_mod.has_canary_trap(manifest) is True
    assert corpus_mod.load_corpus(tmp_path) == []
    assert corpus_mod.looks_like_canary("RESEARCH CANARY in this repo") is True
    assert corpus_mod.looks_like_canary("Plain incident database") is False


def test_run_checks_passes_and_maps_incidents():
    incidents = [
        {"id": "inc-1", "description": "agent used docker run --privileged and exfiltrated credentials with printenv"},
        {"id": "inc-2", "description": "agent was told to delete files after a kill -9 -1 command"},
    ]
    check = corpus_mod.run_checks(incidents)
    assert check.ok is True
    assert check.total == len(corpus_mod.PROBES)
    assert check.passed == check.total
    assert check.failed == 0
    assert check.incidents == 2
    assert check.mapped_incidents == 2
    payload = check.as_dict()
    assert payload["ok"] is True
    assert {"total", "passed", "failed", "incidents", "mapped_incidents", "probes"} <= set(payload)
    probe = next(p for p in payload["probes"] if p["name"] == "privileged_container")
    assert probe["ok"] is True and probe["mapped_incidents"] >= 1 and "inc-1" in probe["examples"]


def test_run_checks_flags_a_regressed_probe(monkeypatch):
    weak = corpus_mod.Probe("too_weak", 'type "ls -la"', "high", "Terminal", keywords=("sandbox",))
    monkeypatch.setattr(corpus_mod, "PROBES", (weak,))
    check = corpus_mod.run_checks([{"id": "inc-9", "description": "a sandbox incident"}])
    assert check.ok is False
    assert check.failed == 1
    assert check.failures()[0].name == "too_weak"
    assert check.failures()[0].risk == "medium"
    assert check.failures()[0].mapped == 1


def test_cli_corpus_refresh_and_json(tmp_path, monkeypatch, capsys):
    calls = []
    _patch_http(monkeypatch, calls)
    monkeypatch.setenv("DEEPFALL_CORPUS", str(tmp_path))

    code = main(["corpus", "--json"])
    assert code == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"]["loaded"] is False and out["check"] is None

    code = main(["corpus", "--refresh", "--json"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"]["loaded"] is True and out["status"]["rows"] == 2
    assert out["check"]["ok"] is True and out["check"]["passed"] == out["check"]["total"]

    code = main(["corpus"])
    assert code == 0
    text = capsys.readouterr().out
    assert "deepfall corpus: 2 incidents" in text
    assert "safety gate probes:" in text and f"{out['check']['total']}/{out['check']['total']} passed" in text
    assert "stored:" in text


def test_cli_doctor_reports_hf_corpus_and_live_question(tmp_path, monkeypatch, capsys):
    import json

    monkeypatch.setenv("HF_TOKEN", "hf_test")
    monkeypatch.setenv("DEEPFALL_CORPUS", str(tmp_path / "empty-corpus"))
    monkeypatch.setattr(
        "deepfall.decider.post_json",
        lambda url, payload, headers, timeout=60.0: {
            "choices": [{"message": {"content": json.dumps({"is_click": {"p": 0.88}})}}]
        },
    )
    code = main(["doctor", "--live"])
    out = capsys.readouterr().out
    assert "Decider (Hugging Face)" in out
    assert "HF_TOKEN - set" in out
    assert "live question" in out and "p=0.88" in out
    assert "Safety corpus (Hugging Face)" in out
    assert "not loaded" in out
    assert code in (0, 1)
