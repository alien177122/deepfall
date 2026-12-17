from deepfall.decider import CloudflareDecider, LocalDecider, parse_answers
from deepfall.grammar import parse
from deepfall.safety import Context, classify, gate


def test_classify_low_risk():
    v = classify(parse("move 1 2"), Context())
    assert v.risk == "low" and v.allowed


def test_classify_high_risk():
    v = classify(parse('type "rm -rf /"'), Context(app="Terminal"))
    assert v.risk == "high" and v.allowed
    assert gate(parse('type "rm -rf /"'), Context(app="Terminal"), "drive").needs_confirm


def test_secure_field_is_blocked():
    v = classify(parse('type #3 "hunter2"'), Context(element_secure=True))
    assert v.blocked
    v = classify(parse("press #3"), Context(element_secure=True))
    assert v.blocked


def test_system_kill_is_high():
    assert classify(parse("press cmd+q"), Context()).risk == "high"
    assert classify(parse("press cmd+s"), Context()).risk == "medium"


def test_dry_run_never_needs_confirmation():
    v = gate(parse('open "https://example.com"'), Context(), "dry-run")
    assert v.needs_confirm is False


def test_paranoid_medium_needs_confirmation():
    assert gate(parse("click 1 2"), Context(), "drive").needs_confirm is False
    assert gate(parse("click 1 2"), Context(), "drive", paranoid=True).needs_confirm is True
    assert gate(parse("click 1 2"), Context(), "drive", paranoid=True, yes=True).needs_confirm is False


def test_parse_answers_shapes():
    body = {
        "result": {
            "model": "jev-1.13.0",
            "answers": {
                "is_urgent": {"type": "noul", "noul": 0.95},
                "department": {"type": "choice", "choice": "billing", "confidence": 0.8,
                               "probabilities": {"billing": 0.87, "technical": 0.13}},
                "frustration": {"type": "score", "score": 1.05, "confidence": 0.93,
                                "legend": {"0": "Calm", "1": "Frustrated", "2": "Very angry"}},
            },
        }
    }
    ans = parse_answers(body)
    assert ans["is_urgent"].value is True
    assert ans["is_urgent"].confidence == 0.95
    assert ans["department"].value == "billing"
    assert ans["frustration"].value == "Frustrated"


def test_parse_answers_direct_shape():
    body = {"answers": {"x": {"type": "noul", "noul": 0.2}}}
    ans = parse_answers(body)["x"]
    assert ans.value is False and abs(ans.confidence - 0.8) < 1e-9


def test_local_decider_rules():
    d = LocalDecider()
    good = d.confirm("open Safari", 'open "Safari"', "Finder", "medium")
    assert good.value is True
    bad = d.confirm("send email", 'press "Delete"', "Mail", "high")
    assert bad.value is False
    bad2 = d.confirm("delete everything", "delete all files", "Finder", "high")
    assert bad2.value is False
    goal = d.goal_met("open Safari", ['open "Safari" -> opened'])
    assert goal.value is True


def test_cloudflare_decider_request(monkeypatch):
    captured = {}

    def fake_post(url, payload, headers, timeout=60.0):
        captured.update(url=url, payload=payload, headers=headers)
        return {"result": {"answers": {"allow": {"type": "noul", "noul": 0.91}}}, "success": True}

    monkeypatch.setattr("deepfall.decider.post_json", fake_post)
    d = CloudflareDecider(model="clef-2", account_id="acc", token="tok", gateway_id="gw")
    ans = d.confirm("open a page", 'open "https://example.com"', "Safari", "medium")
    assert ans.value is True
    assert captured["url"] == "https://api.cloudflare.com/client/v4/accounts/acc/ai/run"
    assert captured["payload"]["model"] == "@cf/cloudflare/clef-2"
    assert captured["payload"]["input"]["questions"]["allow"]["type"] == "noul"
    assert captured["headers"]["cf-aig-gateway-id"] == "gw"


def test_cloudflare_decider_model_alias(monkeypatch):
    captured = {}

    def fake_post(url, payload, headers, timeout=60.0):
        captured.update(payload=payload, headers=headers)
        return {"answers": {"allow": {"type": "noul", "noul": 0.99}}}

    monkeypatch.setattr("deepfall.decider.post_json", fake_post)
    d = CloudflareDecider(model="jev", account_id="acc", token="tok")
    d.confirm("goal", "click 1 2", "Finder")
    assert captured["payload"]["model"] == "typesafe/jev"
    assert "cf-aig-gateway-id" not in captured["headers"]
