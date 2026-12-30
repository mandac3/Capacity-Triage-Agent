import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv
from google import genai
from google.genai import types

from tools import calculator, check_capacity, search_runbook, web_search

load_dotenv()

DATA_DIR = Path(__file__).parent / "data"
MAX_STEPS = 5
CONFIDENCE_THRESHOLD = 0.75
MODEL_NAME = "gemini-3.5-flash-lite"

# Signals that the user wants investigation/remediation, not just queue routing
INVESTIGATION_HINTS = (
    "what should",
    "how",
    "cost",
    "sla",
    "recommend",
    "fallback",
    "outage",
    "status",
    "check",
    "utilization",
)


def load_routing_rules() -> Dict[str, Any]:
    with open(DATA_DIR / "routing_rules.json", "r", encoding="utf-8") as f:
        return json.load(f)


def layer1_match(text: str) -> Dict[str, Any]:
    """Deterministic regex word-boundary match against data/routing_rules.json."""
    rules = load_routing_rules()
    hits = []

    for queue_name, sub_groups in rules.items():
        for sub_name, config in sub_groups.items():
            for kw in config.get("keywords", []):
                if re.search(rf"\b{re.escape(kw)}\b", text, re.IGNORECASE):
                    hits.append({
                        "queue": queue_name,
                        "sub_category": sub_name,
                        "matched_keyword": kw,
                        "severity": config["severity"],
                        "owner": config["owner"],
                        "reason": config["reason"],
                    })
                    break

    if len(hits) == 1:
        return {"status": "matched", "hit": hits[0]}
    if len(hits) > 1:
        return {"status": "ambiguous", "hits": hits}
    return {"status": "none"}


def run_triage(user_prompt: str) -> Dict[str, Any]:
    trace: List[str] = []

    # ── Layer 1: Fixed Rules ───────────────────────────────────────────
    l1 = layer1_match(user_prompt)
    needs_investigation = any(h in user_prompt.lower() for h in INVESTIGATION_HINTS)

    if l1["status"] == "matched" and not needs_investigation:
        hit = l1["hit"]
        trace.append(f"Layer 1: Matched keyword '{hit['matched_keyword']}' in data/routing_rules.json.")
        trace.append("Short-circuited: Skipped Layer 2 (Gemini ReAct loop & external tools).")
        return {
            "layer": "Layer 1: Deterministic Match",
            "route": f"{hit['queue']} ({hit['sub_category']})",
            "severity": hit["severity"],
            "owner": hit["owner"],
            "confidence": 1.0,
            "brief": hit["reason"],
            "trace": trace,
        }

    if l1["status"] == "matched":
        hit = l1["hit"]
        trace.append(
            f"Layer 1: Matched '{hit['matched_keyword']}' -> {hit['queue']} ({hit['sub_category']}), "
            "continuing to Layer 2 because user requested investigation/remediation."
        )
    elif l1["status"] == "ambiguous":
        trace.append(f"Layer 1: Multiple rule matches ({len(l1['hits'])}). Escalating to Layer 2 for disambiguation.")
    else:
        trace.append("Layer 1: No keyword match in data/routing_rules.json. Passing to Layer 2.")

    # ── Layer 2: Gemini ReAct Loop (max_steps = 5) ────────────────────
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is missing from your .env file.")

    client = genai.Client(api_key=api_key)
    tools_map = {
        "check_capacity": check_capacity,
        "search_runbook": search_runbook,
        "web_search": web_search,
        "calculator": calculator,
    }

    system_instruction = (
        "You are CapTriage AI, a read-only capacity and incident triage agent. "
        "Before answering, use your tools to verify facts (capacity utilization via check_capacity, "
        "policies/SLAs via search_runbook, math via calculator, live outages via web_search). "
        "Never claim to have modified production systems. "
        "Respond strictly in JSON with keys: "
        "route (string), severity ('P1'|'P2'|'P3'|'Unknown'), owner (string), "
        "confidence (float 0.0-1.0), brief (markdown Triage Brief), clarifying_question (string or null)."
    )

    contents = [types.Content(role="user", parts=[types.Part.from_text(text=user_prompt)])]
    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        tools=list(tools_map.values()),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.1,
    )

    raw_answer = ""
    for step in range(1, MAX_STEPS + 1):
        print(f"  [Layer 2 - Step {step}] Calling {MODEL_NAME}...")
        resp = client.models.generate_content(model=MODEL_NAME, contents=contents, config=config)

        if resp.function_calls:
            contents.append(resp.candidates[0].content)
            for fc in resp.function_calls:
                args = dict(fc.args) if fc.args else {}
                trace.append(f"Layer 2 (Step {step}) ACT: {fc.name}({args})")
                fn = tools_map.get(fc.name)
                result = fn(**args) if fn else f"Unknown tool: {fc.name}"
                trace.append(f"Layer 2 (Step {step}) OBSERVE: {str(result)[:220]}...")
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part.from_function_response(name=fc.name, response={"result": result})],
                    )
                )
        else:
            raw_answer = resp.text or ""
            trace.append(f"Layer 2 (Step {step}): Produced final triage assessment.")
            break
    else:
        trace.append(f"Layer 2: Reached max_steps={MAX_STEPS} safety cap.")

    cleaned = raw_answer.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        parsed = {
            "route": "Needs Review",
            "severity": "Unknown",
            "owner": "Capacity Triage TPM",
            "confidence": 0.5,
            "brief": raw_answer,
            "clarifying_question": "Could you clarify whether this is a Compute Stockout or a Flex Stockout?",
        }

    # ── Layer 3: Human-in-the-Loop Fallback ───────────────────────────
    confidence = float(parsed.get("confidence", 0.0))
    if confidence < CONFIDENCE_THRESHOLD:
        trace.append(f"Layer 3: Confidence {confidence:.2f} < {CONFIDENCE_THRESHOLD}. Asking human for clarification.")
        return {
            "layer": "Layer 3: Human-in-the-Loop",
            "route": parsed.get("route", "Pending Clarification"),
            "severity": parsed.get("severity", "Unknown"),
            "owner": "Human Reviewer",
            "confidence": confidence,
            "brief": parsed.get("clarifying_question") or "Could you clarify whether this is Compute or Flex?",
            "trace": trace,
        }

    return {
        "layer": "Layer 2: ReAct Agent",
        "route": parsed.get("route", "Unclassified"),
        "severity": parsed.get("severity", "P2"),
        "owner": parsed.get("owner", "Capacity TPM"),
        "confidence": confidence,
        "brief": parsed.get("brief", ""),
        "trace": trace,
    }


if __name__ == "__main__":
    test_prompts = [
        "Provisioning failing for K1 in us-east.",
        "K1 is out of capacity in us-east. What should we do?",
        "Need help with something urgent.",
    ]
    for p in test_prompts:
        print("\n" + "=" * 70)
        print(f"PROMPT: {p}")
        out = run_triage(p)
        print(f"LAYER: {out['layer']} | ROUTE: {out['route']} | SEV: {out['severity']} | CONF: {out['confidence']}")
        print(f"BRIEF:\n{out['brief']}")
        print("TRACE:")
        for line in out["trace"]:
            print(f"  - {line}")