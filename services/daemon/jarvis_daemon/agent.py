"""Agent loop: decide (LLM or router) -> validate -> execute respecting tiers,
approval cards, pause/kill-switch, step limits. Pure logic over ToolContext."""
from __future__ import annotations
import threading, uuid

from . import tools as T
from .llm import llm_decide, route_intent, LLMUnavailable
from .policy import classify, needs_approval, PolicyError
from .workflows import workflow_steps


class Context:
    def __init__(self, settings, audit):
        self.settings = settings
        self.audit = audit
        self.paused = False
        self.abort = threading.Event()
        self.approvals = {}       # id -> {tool, args, preview, mode, remaining}
        self.plans = {}           # id -> {steps, mode}
        self.lock = threading.Lock()


def _audit(ctx, **kw):
    try:
        ctx.audit.append(kw)
    except Exception:
        pass


def execute_one(ctx: Context, tool: str, args: dict, mode: str, approved=False, consent=False) -> dict:
    """Run a single tool if policy allows; else return an approval_required step."""
    preview = T.preview(tool, args)
    tier = classify(tool, args, ctx.settings)
    step = {"tool": tool, "args": args, "tier": tier, "preview": preview, "status": "pending"}
    if ctx.paused:
        step.update(status="blocked", error="JARVIS is paused (kill-switch on). Unpause to run actions.")
        _audit(ctx, kind="tool", tool=tool, args=args, status="blocked-paused")
        return step
    err = T.validate_call(tool, args)
    if err:
        step.update(status="error", error=err)
        return step
    tier_approval = needs_approval(tool, args, mode, ctx.settings)
    if tier == "low" and consent:
        tier_approval = False  # explicit workflow/plan click consents to low-risk only; high always asks
    if not approved and tier_approval:
        aid = uuid.uuid4().hex[:12]
        with ctx.lock:
            ctx.approvals[aid] = {"tool": tool, "args": args, "preview": preview, "mode": mode}
        step.update(status="approval_required", approval_id=aid)
        _audit(ctx, kind="approval_requested", tool=tool, args=args, tier=tier)
        return step
    fn = T.REGISTRY[tool][2]
    try:
        result = fn(ctx, args)
        step.update(status="ok", result=result)
        if result.get("undo"):
            step["undo"] = result["undo"]
        _audit(ctx, kind="tool", tool=tool, args=args, tier=tier, status="ok",
               summary=result.get("summary", "")[:300])
    except PolicyError as e:
        step.update(status="error", error=str(e))
        _audit(ctx, kind="tool", tool=tool, args=args, tier=tier, status="policy-blocked", error=str(e))
    except Exception as e:  # tool failures are data, not crashes
        step.update(status="error", error=str(e)[:500])
        _audit(ctx, kind="tool", tool=tool, args=args, tier=tier, status="error", error=str(e)[:300])
    return step


def run_steps(ctx, calls: list[dict], mode: str, consent=False):
    """Execute calls sequentially, stopping at the first approval. Returns (steps, pending_remaining)."""
    steps, remaining = [], []
    for i, c in enumerate(calls[: ctx.settings.max_turns]):
        if ctx.abort.is_set():
            steps.append({"tool": c["tool"], "args": c.get("args", {}), "status": "aborted",
                          "error": "Aborted by user."})
            remaining = calls[i:]
            break
        step = execute_one(ctx, c["tool"], c.get("args", {}), mode, consent=consent)
        steps.append(step)
        if step["status"] == "approval_required":
            remaining = calls[i + 1:]
            break
    return steps, remaining


def handle_chat(ctx: Context, message: str, mode: str = "chat") -> dict:
    ctx.abort.clear()
    decision, provider = None, "local-intent-router"
    if ctx.settings.provider != "router":
        msgs = [{"role": "user", "content": message}]
        for attempt in range(2):  # one retry on malformed tool JSON
            try:
                decision = llm_decide(ctx.settings, msgs)
                provider = decision.get("provider", provider)
                break
            except ValueError as e:
                msgs.append({"role": "assistant", "content": "invalid"})
                msgs.append({"role": "user", "content": f"Your last reply was invalid ({e}). "
                                                         "Reply with ONLY the JSON object again."})
            except LLMUnavailable:
                break
    if decision is None:
        decision = route_intent(message)
        provider = decision.get("provider", provider)
    _audit(ctx, kind="chat", mode=mode, provider=provider, message=message[:500])

    if decision.get("workflow"):
        wf = workflow_steps(decision["workflow"], ctx.settings, dry_run=True)
        if wf["dry_run"]:
            pid = uuid.uuid4().hex[:12]
            ctx.plans[pid] = {"steps": wf["preview_moves"] and
                              [{"tool": "move_path", "args": {"src": m["src"], "dst": m["dst"]}} for m in wf["preview_moves"]]
                              or wf["steps"], "mode": mode, "workflow": wf["id"]}
            return {"reply": wf["note"], "provider": provider, "mode": mode, "steps": [],
                    "workflow": wf, "plan_id": pid}
        return {"reply": wf["note"], "provider": provider, "mode": mode, "steps": [],
                "workflow": wf}

    calls = decision.get("tool_calls") or []
    if mode == "plan" and calls:
        pid = uuid.uuid4().hex[:12]
        ctx.plans[pid] = {"steps": calls, "mode": mode}
        plan_steps = [{"tool": c["tool"], "args": c.get("args", {}),
                       "tier": classify(c["tool"], c.get("args", {}), ctx.settings),
                       "preview": T.preview(c["tool"], c.get("args", {})), "status": "planned"}
                      for c in calls]
        return {"reply": "Plan ready — nothing executed. Review, then Execute.",
                "provider": provider, "mode": mode, "steps": plan_steps, "plan_id": pid}

    steps, remaining = run_steps(ctx, calls, mode)
    out = {"reply": decision.get("reply", ""), "provider": provider, "mode": mode, "steps": steps}
    if remaining or any(s["status"] == "approval_required" for s in steps):
        pend = next((s for s in steps if s["status"] == "approval_required"), None)
        if pend:
            ctx.approvals[pend["approval_id"]]["remaining"] = remaining
            out["approval"] = pend
    return out


def approve(ctx: Context, approval_id: str) -> dict:
    with ctx.lock:
        ap = ctx.approvals.pop(approval_id, None)
    if not ap:
        return {"error": "approval not found or already decided"}
    _audit(ctx, kind="approval_granted", tool=ap["tool"], args=ap["args"])
    step = execute_one(ctx, ap["tool"], ap["args"], ap.get("mode", "chat"), approved=True)
    steps = [step]
    remaining = ap.get("remaining") or []
    more, rest = run_steps(ctx, remaining, ap.get("mode", "chat"))
    steps += more
    result = {"steps": steps}
    pend = next((s for s in steps if s["status"] == "approval_required"), None)
    if pend:
        ctx.approvals[pend["approval_id"]]["remaining"] = rest
        result["approval"] = pend
    return result


def deny(ctx: Context, approval_id: str) -> dict:
    with ctx.lock:
        ap = ctx.approvals.pop(approval_id, None)
    if not ap:
        return {"error": "approval not found or already decided"}
    _audit(ctx, kind="approval_denied", tool=ap["tool"], args=ap["args"])
    return {"steps": [{"tool": ap["tool"], "args": ap["args"], "status": "denied",
                        "preview": ap.get("preview", "")}]}


def run_plan(ctx: Context, plan_id: str) -> dict:
    with ctx.lock:
        plan = ctx.plans.pop(plan_id, None)
    if not plan:
        return {"error": "plan not found or already executed"}
    steps, remaining = run_steps(ctx, plan["steps"], "auto-safe", consent=True)
    out = {"steps": steps}
    pend = next((s for s in steps if s["status"] == "approval_required"), None)
    if pend:
        ctx.approvals[pend["approval_id"]]["remaining"] = remaining
        out["approval"] = pend
    return out


def run_workflow(ctx: Context, workflow_id: str, dry_run: bool, mode: str = "auto-safe") -> dict:
    wf = workflow_steps(workflow_id, ctx.settings, dry_run=dry_run)
    if wf.get("dry_run"):
        pid = uuid.uuid4().hex[:12]
        moves = [{"tool": "move_path", "args": {"src": m["src"], "dst": m["dst"]}} for m in wf["preview_moves"]]
        ctx.plans[pid] = {"steps": moves, "mode": mode, "workflow": workflow_id}
        return {"workflow": wf, "steps": [], "plan_id": pid}
    # Explicit workflow click = consent for low-risk steps; high-risk still needs its card.
    steps, remaining = run_steps(ctx, wf["steps"], mode, consent=True)
    out = {"workflow": wf, "steps": steps}
    pend = next((s for s in steps if s["status"] == "approval_required"), None)
    if pend:
        ctx.approvals[pend["approval_id"]]["remaining"] = remaining
        out["approval"] = pend
    return out
