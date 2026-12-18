"""Which model each stage uses, per provider.

Routes:
  parse    - pull fixed fields out of short customer text. Small, cheap, fast.
  discover - write questions and extract the mold from a long transcript once
             per order. Needs reading accuracy more than speed.
  decide   - choose an action plan per delivery against the mold. Runs ~40-400
             times a shift, under a delivery deadline, so it must be fast; the
             guards in products/generic/guards.py make a wrong plan safe, so a
             mid-size model is enough.

Every change to this table is appended to ROUTING_CHANGES with its reason, and
RESULTS.md reports the measured effect from the ledger.
"""
import os

# Each route is a fallback chain: the first model that answers wins; a timeout
# or 429/5xx moves to the next one, so one overloaded model cannot stall a
# delivery past its deadline.
ROUTES = {
    "gemini": {
        "parse": ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"],
        "discover": ["gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-3.5-flash"],
        "decide": ["gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"],
    },
    # OpenRouter model ids: verified against /api/v1/models before a run.
    "openrouter": {
        "parse": ["google/gemini-3.5-flash-lite", "google/gemini-3.1-flash-lite", "openai/gpt-4.1-nano"],
        "discover": ["google/gemini-3-flash-preview", "openai/gpt-4.1-mini", "anthropic/claude-haiku-4.5"],
        "decide": ["google/gemini-3-flash-preview", "openai/gpt-4.1-mini", "anthropic/claude-haiku-4.5"],
    },
    # Sim Hours' gateway: the model names it serves are not known until the
    # sandbox run; overridable with HARNESS_MODEL_<ROLE> (comma-separated).
    "simhours": {
        "parse": ["gpt-4o-mini", "claude-haiku-4-5"],
        "discover": ["gpt-4.1-mini", "claude-haiku-4-5", "gpt-4o-mini"],
        "decide": ["gpt-4.1-mini", "claude-haiku-4-5", "gpt-4o-mini"],
    },
}

# Per-attempt timeout (seconds) by route: decide runs under a delivery deadline.
TIMEOUTS = {"parse": 15, "decide": 25, "discover": 40}

# Gemini's OpenAI-compatible endpoint counts hidden thinking tokens against
# max_tokens; with the default effort a 2-page mold got cut off mid-JSON
# (ledger 2026-12-18, discovery.extract_mold, parse_failed). Only sent to Gemini.
REASONING_EFFORT = {"parse": "low", "decide": "low", "discover": "low"}
MAX_TOKENS = {"parse": 2000, "decide": 6000, "discover": 24000}

# Extra passes over the whole chain after every model failed (HTTP 429 hits all
# models on one key together: ledger 2026-12-18, a change-order extraction lost
# to 429s on all three models).
RETRY_ROUNDS = {"parse": 0, "decide": 4, "discover": 3}
RETRY_SLEEP = {"decide": 3, "discover": 4}

ROUTING_CHANGES = [
    {"date": "2026-12-18", "change": "provider: Gemini free tier -> OpenRouter (when OPENROUTER_API_KEY is set)",
     "reason": "Gemini free tier allows 20 requests per model per day (HTTP 429 RESOURCE_EXHAUSTED, "
               "GenerateRequestsPerDayPerProjectPerModel-FreeTier); Larkspur attempt 1 used it up mid-shift and "
               "decisions failed, a cause of 111 timed-out deliveries"},
    {"date": "2026-12-18", "change": "decide: retry rounds 1 -> 4 (backoff 3/6/9/12s), at most 2 decisions in flight",
     "reason": "Larkspur attempt 1: HTTP 429 on all three models under live load; a ticket had no decision and went "
               "to a person. Deliveries allow 120s, so ~30s of backoff still answers in time"},
    {"date": "2026-12-17", "change": "parse: OpenAI gpt-4o-mini -> gemini-flash-lite-latest",
     "reason": "provided OpenAI key had no billing credit (insufficient_quota); every ticket parse failed"},
    {"date": "2026-12-18", "change": "decide/discover added: gemini-3-flash-preview first, lite models as fallback",
     "reason": "general runtime needs the model to read rules and pick actions, not just extract fields; "
               "gemini-flash-latest timed out at 60s and gemini-3.8-flash returned 503 when measured, while "
               "gemini-3-flash-preview answered in ~1.5s (curl timings, 2026-12-18)"},
    {"date": "2026-12-18", "change": "parse: gemini-flash-lite-latest -> gemini-3.5-flash-lite first",
     "reason": "0.45s vs 0.64s on the same probe; flash-lite-latest kept as fallback after two 503s in the ledger"},
    {"date": "2026-12-18", "change": "discover: fallback order 3-flash-preview -> 3.5-flash-lite -> 3.5-flash; timeout 90s -> 40s",
     "reason": "first fake-world build took 243s: 3-flash-preview stalled and each fallback to 3.5-flash took ~28-31s "
               "(ledger, discovery.write_*); a lite fallback answers in ~1s"},
]


def models_for(role, provider_name):
    override = os.environ.get(f"HARNESS_MODEL_{role.upper()}")
    if override:
        return [m.strip() for m in override.split(",") if m.strip()]
    table = ROUTES.get(provider_name) or ROUTES["gemini"]
    return list(table.get(role) or table["decide"])


def timeout_for(role):
    return TIMEOUTS.get(role, 30)


def max_tokens_for(role):
    return MAX_TOKENS.get(role, 6000)
