import ast
import json
import operator
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

load_dotenv()

DATA_DIR = Path(__file__).parent / "data"

# Safe AST operators for calculator()
_ALLOWED_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
}


def check_capacity(target: str, region: Optional[str] = None) -> str:
    """Read-only lookup of current VM family or Flex service utilization from capacity_dashboard.json.

    Args:
        target: VM family (e.g., 'K1', 'M3', 'K3'), generation ('Old Gen', 'New Gen'),
                Flex service (e.g., 'PulseMetrics', 'VaultDB', 'GridStore'), or 'all'.
        region: Optional region filter (e.g., 'us-east', 'us-west', 'eu-west', 'ap-south').
    """
    dashboard_path = DATA_DIR / "capacity_dashboard.json"
    if not dashboard_path.exists():
        return json.dumps({"error": "capacity_dashboard.json not found."})

    with open(dashboard_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    t = target.strip().lower()
    r = region.strip().lower() if region else None

    matches = []
    for pool in data.get("compute_pools", []):
        if (t in ("all", pool["vm_family"].lower(), pool["generation"].lower())) and (
            r is None or pool["region"].lower() == r
        ):
            matches.append(pool)

    for svc in data.get("flex_services", []):
        if t in ("all", "flex", svc["service"].lower()) and (
            r is None or svc["region"].lower() == r
        ):
            matches.append(svc)

    if not matches:
        return json.dumps(
            {"message": f"No capacity data found for target='{target}', region='{region}'."}
        )

    return json.dumps(
        {"last_updated": data.get("last_updated"), "results": matches}, indent=2
    )


def search_runbook(query: str) -> str:
    """Search local operational runbooks (data/runbooks.json) by keyword.

    Args:
        query: Keywords such as 'K1', 'old gen', 'SLA', 'fallback', or 'PulseMetrics'.
    """
    runbooks_path = DATA_DIR / "runbooks.json"
    if not runbooks_path.exists():
        return json.dumps({"error": "runbooks.json not found."})

    with open(runbooks_path, "r", encoding="utf-8") as f:
        runbooks = json.load(f)

    terms = [t.strip().lower() for t in query.split() if t.strip()]
    matches = []
    for rb in runbooks:
        haystack = " ".join(
            [
                rb.get("id", ""),
                rb.get("category", ""),
                " ".join(rb.get("keywords", [])),
                rb.get("policy", ""),
                rb.get("escalation", ""),
            ]
        ).lower()
        if any(term in haystack for term in terms):
            matches.append(rb)

    if not matches:
        return json.dumps({"message": f"No runbooks matched query='{query}'."})

    return json.dumps({"results": matches}, indent=2)


def _eval_node(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_OPS:
        return _ALLOWED_OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_OPS:
        return _ALLOWED_OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError(f"Unsupported expression element: {type(node).__name__}")


def calculator(expression: str) -> str:
    """Safely evaluate arithmetic expressions for cost and capacity math.

    Args:
        expression: Simple math string, e.g. '4 * 0.45 * 730'.
    """
    try:
        tree = ast.parse(expression.strip(), mode="eval")
        result = _eval_node(tree.body)
        return json.dumps({"expression": expression, "result": round(float(result), 4)})
    except Exception as e:
        return json.dumps({"error": f"Invalid expression '{expression}': {e}"})


def web_search(query: str) -> str:
    """Search the public web via Tavily for live cloud outages or CVEs (read-only).

    Args:
        query: Search query string, e.g. 'us-east cloud outage today'.
    """
    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        return json.dumps({"warning": "TAVILY_API_KEY not set in .env; skipping live web search."})

    try:
        from tavily import TavilyClient

        client = TavilyClient(api_key=api_key)
        response = client.search(query=query, max_results=3)
        snippets = [
            {"title": r.get("title"), "url": r.get("url"), "content": r.get("content", "")[:250]}
            for r in response.get("results", [])
        ]
        return json.dumps({"query": query, "results": snippets}, indent=2)
    except Exception as e:
        return json.dumps({"error": f"Web search failed: {e}"})


if __name__ == "__main__":
    print("--- 1. check_capacity('K1') ---")
    print(check_capacity("K1"))
    print("\n--- 2. check_capacity('New Gen') ---")
    print(check_capacity("New Gen"))
    print("\n--- 3. search_runbook('old gen fallback') ---")
    print(search_runbook("old gen fallback"))
    print("\n--- 4. calculator('4 * 0.45 * 730') ---")
    print(calculator("4 * 0.45 * 730"))