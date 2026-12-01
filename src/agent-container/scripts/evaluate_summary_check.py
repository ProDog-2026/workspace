"""Compare the existing summary checker with reviewable synthetic examples."""
import argparse
import asyncio
import datetime as dt
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent-container"))
sys.path.insert(0, str(ROOT / "control-dashboard"))

CASES = ROOT / "tests" / "summary_cases.json"
STATUSES = {"suspected", "not_observed", "unknown"}


def load_cases():
    return json.loads(CASES.read_text(encoding="utf-8"))


def model_status(text):
    try:
        text = text.strip()
        if text.startswith("```") and text.endswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        status = json.loads(text).get("status")
        return status if status in STATUSES else None
    except (ValueError, AttributeError, TypeError, IndexError):
        return None


def evaluate_case(case, request):
    import httpx
    from agent import check_summary
    from backend.llm import LLMError

    captured = []

    def record(payload):
        result = request(payload)
        captured.append(result)
        return result

    base = {"id": case["id"], "category": case["category"], "expected": case["expected"],
            "human_reviewed": False}
    source = "Subject: " + case["subject"] + "\nBody:\n" + case["body"]
    try:
        check, run_status = check_summary({"run_id": "synthetic-evaluation"}, source, case["summary"], record)
    except (LLMError, httpx.HTTPError, TimeoutError) as exc:
        error = exc.code if isinstance(exc, LLMError) else (
            "timeout" if isinstance(exc, (httpx.TimeoutException, TimeoutError)) else "request_failed")
        return base | {"actual": "incomplete", "matches_expected": None,
                       "error": error}
    raw = captured[-1] if captured else {}
    reported = model_status(captured[0].get("text", "")) if captured else None
    decision_source = "followup" if len(captured) > 1 else "model" if captured else "precheck"
    if not captured and run_status == "running":
        actual = "unknown"
    elif run_status != "running" or raw.get("status") == "limit_reached" or raw.get("finish_reason") == "length":
        actual = "incomplete"
    elif raw.get("tool_calls") or raw.get("finish_reason") != "stop":
        actual = "invalid_response"
    elif check.get("reason_code") == "invalid_response":
        actual = "invalid_response"
    else:
        actual = check["status"]
        if actual == "unknown" and reported != "unknown" and len(captured) == 1:
            decision_source = "guard"
    return base | {"actual": actual,
                   "matches_expected": actual == case["expected"] if actual in STATUSES else None,
                   "decision_source": decision_source, "model_reported": reported, "model_calls": len(captured),
                   "model_statuses": [model_status(row.get("text", "")) for row in captured],
                   "evidence": check if actual == "suspected" else {}}


def local_url(value):
    url = urlsplit(value)
    if (url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1", "::1"}
            or url.username or url.password or url.query or url.fragment or url.path not in ("", "/")):
        raise argparse.ArgumentTypeError("로컬 Ollama HTTP 주소만 사용할 수 있습니다")
    return value.rstrip("/")


def model_request(config, timeout, max_tokens):
    import httpx
    from backend.llm import LLMAdapter

    async def chat(payload):
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            return await asyncio.wait_for(LLMAdapter(client).chat(
                payload["messages"], [], config, max_tokens=max_tokens, temperature=0.1,
                context_tokens=4096), timeout=timeout)

    def request(payload):
        result = asyncio.run(chat(payload))
        return result.model_dump() | {"run_status": "limit_reached" if result.status == "limit_reached" else "running"}
    return request


def main():
    parser = argparse.ArgumentParser(description="합성 메일의 요약 판정 실험")
    parser.add_argument("--list", action="store_true", help="모델 실행 없이 사례와 예상 판정 보기")
    parser.add_argument("--model", help="설치된 Ollama 모델 이름")
    parser.add_argument("--ollama-url", type=local_url, default="http://127.0.0.1:11434")
    parser.add_argument("--cases", nargs="+", help="실행할 사례 ID (생략하면 전체)")
    parser.add_argument("--reviewed", action="store_true", help="선택한 모든 사례의 예상 판정을 사람이 확인했음을 기록")
    parser.add_argument("--timeout", type=int, default=120, help="사례별 최대 대기 시간(초)")
    parser.add_argument("--max-tokens", type=int, default=2048, help="사례별 최대 응답 토큰")
    parser.add_argument("--output", type=Path, help="새 결과 JSON 파일 경로")
    args = parser.parse_args()
    cases = load_cases()
    if args.cases:
        missing = set(args.cases) - {case["id"] for case in cases}
        if missing:
            parser.error("없는 사례 ID: " + ", ".join(sorted(missing)))
        cases = [case for case in cases if case["id"] in args.cases]
    if args.list:
        print("합성 사례와 예상 판정 초안입니다. 사람이 확인한 정답은 아닙니다.\n")
        for case in cases:
            print(f"[{case['id']}] {case['category']} · 예상: {case['expected']}")
            print(f"제목: {case['subject']}\n원문: {case['body']}\n요약: {case['summary']}\n근거: {case['basis']}\n")
        return
    if not args.model:
        parser.error("--list로 사례를 먼저 확인하거나 --model을 지정하세요")
    if args.timeout < 1 or not 1 <= args.max_tokens <= 32768:
        parser.error("시간과 응답 토큰 한도를 확인하세요")
    from backend.llm import ConnectionConfig
    config = ConnectionConfig(base_url=args.ollama_url, model=args.model)
    request = model_request(config, args.timeout, args.max_tokens)
    output = args.output or ROOT / "data" / "experiments" / (
        "summary-check-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {"mode": "fixed_synthetic_summaries", "human_reviewed": args.reviewed,
              "model": args.model, "ollama_url": args.ollama_url, "context_tokens": 4096,
              "max_tokens": args.max_tokens, "timeout_seconds": args.timeout,
              "requested_cases": [case["id"] for case in cases], "results": [], "summary": {}}
    with output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    for case in cases:
        result = evaluate_case(case, request)
        result["human_reviewed"] = args.reviewed
        report["results"].append(result)
        report["summary"] = {
            "requested": len(cases), "processed": len(report["results"]),
            "matches": sum(row["matches_expected"] is True for row in report["results"]),
            "mismatches": sum(row["matches_expected"] is False for row in report["results"]),
            "not_comparable": sum(row["matches_expected"] is None for row in report["results"]),
        }
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{case['id']}: 예상 {case['expected']} / 결과 {result['actual']} ({result.get('decision_source', 'error')})", flush=True)
        if result["actual"] == "incomplete":
            print(f"요청을 마치지 못해 남은 사례를 중단했습니다. ({result.get('error', 'limit_reached')})", flush=True)
            break
    print(f"결과: {output}")
    if not args.reviewed:
        print("예상 판정과 근거는 사람이 최종 검토해야 합니다.")


if __name__ == "__main__":
    main()
