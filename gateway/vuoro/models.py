"""Resolve the wrapper's two subscription runtimes, preserving existing agent choices."""
import json
import re
from connections import CONFIG, write

SUGGESTED = {"claude": "anthropic/claude-opus-5-6", "codex": "openai/gpt-6-astra"}
RUNTIME = {"claude": "claude-cli", "codex": "codex"}


def primary(settings):
    model = settings.get("model") or {}
    return model if isinstance(model, str) else model.get("primary")


def candidate(defaults, provider):
    models = defaults.get("models") or {}
    prefix = SUGGESTED[provider].split("/")[0] + "/"
    options = [ref for ref, value in models.items() if ref.startswith(prefix)
               and re.fullmatch(r"[a-z0-9./_-]{3,100}", ref)
               and (value or {}).get("agentRuntime", {}).get("id") == RUNTIME[provider]]
    return SUGGESTED[provider] if SUGGESTED[provider] in options or not options else options[0]


def model_info(config):
    agents = config.get("agents", {})
    defaults = agents.get("defaults", {})
    main = next((a for a in agents.get("list", []) if a.get("id") == "main"), {})
    override = primary(main)
    ref = override or primary(defaults)
    return {"primary": ref.split("@")[0] if ref else None, "override": bool(override),
            "choices": {p: candidate(defaults, p) for p in SUGGESTED}}


def choose(provider, *, replace=False):
    config = json.loads(CONFIG.read_text())
    info = model_info(config)
    if info["override"] or (info["primary"] and not replace):
        return info
    defaults = config.setdefault("agents", {}).setdefault("defaults", {})
    ref = info["choices"][provider]
    if isinstance(defaults.get("model"), str):
        defaults["model"] = {"primary": ref}
    else:
        defaults.setdefault("model", {})["primary"] = ref
    entry = defaults.setdefault("models", {}).setdefault(ref, {})
    entry.setdefault("agentRuntime", {})["id"] = RUNTIME[provider]
    write(CONFIG, json.dumps(config, indent=2) + "\n")
    return model_info(config)
