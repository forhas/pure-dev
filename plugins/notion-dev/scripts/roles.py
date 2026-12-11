"""The model and effort each session role runs with (spec §5.6); per-project overrides in config.

Defaults follow the spec's criteria: the strongest model on the last gate before product code
merges, Opus for open-ended work, Sonnet for bounded, Haiku for mechanical, effort explicit per
role. Fixing review findings runs as the lane's build role. Fable is never a default; a project
may choose it per role under `models.<role>`. An effort of None passes no `--effort` (the
spec gives the scout and fact-check roles a model only). Standard library only.
"""
import os
import sys

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from runtime import Invalid, require

MODELS = ("opus", "sonnet", "haiku", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULTS = {
    "build-product": ("opus", "high"),
    "build-internal": ("sonnet", "high"),
    "review-product": ("opus", "high"),
    "review-internal": ("sonnet", "high"),
    "record": ("sonnet", "medium"),
    "exploration": ("opus", "high"),
    "scout": ("haiku", None),
    "fact-check": ("sonnet", None),
    "carlos": ("sonnet", "medium"),
    "carlos-advisor": ("opus", "high"),
}


def resolve(config, role):
    """(model, effort) for `role`: `config["models"][role]` over the default, key by key.

    An override outside the allowed values is refused rather than passed to the CLI, which
    would otherwise start a session on whatever the CLI makes of it.
    """
    require(role in DEFAULTS, "unknown role " + repr(role) + "; one of " + ", ".join(sorted(DEFAULTS)))
    model, effort = DEFAULTS[role]
    override = ((config or {}).get("models") or {}).get(role)
    if override is None:
        return model, effort
    where = "models." + role
    if not isinstance(override, dict) or set(override) - {"model", "effort"}:
        raise Invalid(where + " must be an object with `model` and/or `effort`")
    if "model" in override:
        require(override["model"] in MODELS, where + ".model must be one of " + ", ".join(MODELS))
        model = override["model"]
    if "effort" in override:
        require(override["effort"] in EFFORTS, where + ".effort must be one of " + ", ".join(EFFORTS))
        effort = override["effort"]
    return model, effort


TIERS = ("haiku", "sonnet", "opus")


def escalate(model, effort):
    """The tier a retry runs on (spec §5.6: never retry on the same model): the next model up;
    at the top (opus, or a project's fable) the same model with effort one step up, at most
    `high`, never lowered. A role-less launch has no tier: (None, None) stays."""
    if model is None:
        return model, effort
    if model in TIERS[:-1]:
        return TIERS[TIERS.index(model) + 1], effort
    if effort is None:
        return model, "high"
    step = EFFORTS.index(effort)
    return model, EFFORTS[step + 1] if step < EFFORTS.index("high") else effort
