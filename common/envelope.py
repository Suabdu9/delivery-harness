"""Sim Hours world calls all come back in one envelope:
    {"ok": bool, "data": ..., "error": {...} | null, "grade": ...}
Core world tools (view, ask_person) put their fields directly under "data";
service tools (helpdesk_*, payments_*, ...) nest them as data.response.
Every caller goes through these helpers, so an unread envelope can't silently
turn into an empty brief again (see CLAIMS.md, attempt 3).
"""

import json

WORLD_TOOLS = {"view", "ask_person", "mark_build_complete", "report_change_live", "practice_reset"}


def is_error(result):
    """A call failed if the envelope says so (ok: false) OR if the service
    itself refused it inside an ok envelope: {"ok": true, "data": {"status":
    "error", "response": {"error": "channel_unknown"}}}. Missing the second
    case counted refused writes as done (Larkspur attempt 1, approvals)."""
    if not isinstance(result, dict):
        return False
    if result.get("ok") is False:
        return True
    data = result.get("data")
    if isinstance(data, dict):
        if data.get("status") == "error":
            return True
        resp = data.get("response")
        if isinstance(resp, dict) and resp.get("error") and len(resp) <= 3:
            return True
    return False


def error_of(result):
    if isinstance(result, dict):
        err = result.get("error")
        if isinstance(err, dict):
            return f"{err.get('code')}: {err.get('message')}"
        if err:
            return str(err)
        data = result.get("data")
        if isinstance(data, dict):
            resp = data.get("response")
            if isinstance(resp, dict) and resp.get("error"):
                detail = {k: v for k, v in resp.items() if k != "error"}
                return f"{resp['error']}" + (f" {json.dumps(detail)[:300]}" if detail else "")
            if data.get("status") == "error":
                return "service returned status=error"
    return None


def core(result):
    """Payload of a core world tool (view, ask_person, ...)."""
    if isinstance(result, dict) and "data" in result and "ok" in result:
        return result.get("data") or {}
    return result


def service(result, collapse=True):
    """Payload of a service tool. With collapse, {"order": {...}} -> {...}."""
    if isinstance(result, dict) and "ok" in result and "data" in result:
        if is_error(result):
            return {}
        data = result.get("data")
        if isinstance(data, dict):
            resp = data.get("response", data)
            if collapse and isinstance(resp, dict) and len(resp) == 1:
                return next(iter(resp.values()))
            return resp
        return data
    return result
