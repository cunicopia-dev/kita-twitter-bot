"""Template control plane.

Chooses which card layout renders a given payload, based on what the data can
actually support rather than on chance.

`_pick_variant()` picks a CSS *ground* (paper / v-center / v-ink) for one fixed
layout. This is the layer above: it picks the layout itself. The two compose —
the selector returns a template, the variant system then dresses it.

Selection is a specificity cascade, not qualify-or-default:

  1. Keep every enabled template for the post_type whose requirements the
     payload satisfies.
  2. Prefer the MOST SPECIFIC survivors — a template demanding a 3-item
     cluster is a better match for cluster data than one demanding only an
     identifier, so it wins whenever both qualify.
  3. Break ties inside that tier by weight, randomly, so a timeline showing the
     same kind of story twice does not show the same card twice.
  4. If nothing qualifies, fall back to the post_type's declared default.
  5. If even the default does not qualify, return None and say so loudly. The
     payload is malformed; rendering it would emit a card with blank fields,
     which is exactly the class of silent failure this codebase keeps hitting.
"""

import json
import logging
import random
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MANIFEST_PATH = Path(__file__).resolve().parent.parent / "templates" / "manifest.json"


class TemplateChoice:
    """A resolved template plus why it was chosen (for logging and tests)."""

    def __init__(self, entry: Dict[str, Any], reason: str, candidates: List[str]):
        self.id: str = entry["id"]
        self.file: str = entry["file"]
        self.post_type: str = entry["post_type"]
        self.entry = entry
        self.reason = reason
        self.candidates = candidates

    def __repr__(self) -> str:
        return f"<TemplateChoice {self.id} ({self.reason})>"


@lru_cache(maxsize=1)
def load_manifest() -> List[Dict[str, Any]]:
    """Read and validate the manifest once per container."""
    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"Template manifest missing: {MANIFEST_PATH}")

    entries = json.loads(MANIFEST_PATH.read_text()).get("templates", [])

    # A post_type with two defaults has an ambiguous fallback; catch it here
    # rather than discovering it when a payload is malformed at 14:00 UTC.
    seen_defaults: Dict[str, str] = {}
    for e in entries:
        if e.get("default"):
            pt = e["post_type"]
            if pt in seen_defaults:
                raise ValueError(
                    f"post_type '{pt}' has two defaults: "
                    f"{seen_defaults[pt]} and {e['id']}"
                )
            seen_defaults[pt] = e["id"]
    return entries


def _value_size(value: Any) -> Optional[int]:
    """Length for sized values, the number itself for ints. None if neither."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, (str, list, tuple, dict)):
        return len(value)
    return None


def _unmet(requires: Dict[str, Any], data: Dict[str, Any]) -> List[str]:
    """Return the requirements this payload fails; empty means it qualifies."""
    problems: List[str] = []

    for field in requires.get("fields", []):
        value = data.get(field)
        # 0 is a legitimate value (zero signal changes); only reject
        # absent/empty/blank.
        if value is None or value == "" or value == [] or value == {}:
            problems.append(f"missing field '{field}'")
        elif isinstance(value, str) and not value.strip():
            problems.append(f"blank field '{field}'")

    for field, minimum in requires.get("min_len", {}).items():
        size = _value_size(data.get(field))
        if size is None or size < minimum:
            problems.append(f"{field} len {size} < {minimum}")

    for field, minimum in requires.get("min_count", {}).items():
        size = _value_size(data.get(field))
        if size is None or size < minimum:
            problems.append(f"{field} count {size} < {minimum}")

    for field, maximum in requires.get("max_count", {}).items():
        size = _value_size(data.get(field))
        if size is not None and size > maximum:
            problems.append(f"{field} count {size} > {maximum}")

    return problems


def _specificity(entry: Dict[str, Any]) -> int:
    """How demanding a template is. More constraints = a tighter data fit.

    An explicit `priority` overrides the computed value. Counting constraints
    alone gets this wrong when two templates target genuinely different shapes:
    K3_record requires one more field than K2_editorial, so it outranked K2 on
    every payload and K2 could never be selected at all. Threshold constraints
    (min_len / min_count) discriminate harder than a field merely being present,
    so they count double, and `priority` remains the manual override.
    """
    if "priority" in entry:
        return int(entry["priority"])
    r = entry.get("requires", {})
    return (
        len(r.get("fields", []))
        + 2 * len(r.get("min_len", {}))
        + 2 * len(r.get("min_count", {}))
        + 2 * len(r.get("max_count", {}))
    )


def unreachable(post_type: str) -> List[str]:
    """Enabled templates that can never win, whatever the payload.

    A template outranked by a strictly-less-demanding one is dead config: it
    will never render, and nothing else would ever tell you.
    """
    enabled = [e for e in load_manifest()
               if e["post_type"] == post_type and e.get("enabled", False)]
    dead = []
    for e in enabled:
        req = e.get("requires", {})
        fields = set(req.get("fields", []))
        thresholds = {**req.get("min_len", {}), **req.get("min_count", {})}
        for other in enabled:
            if other["id"] == e["id"] or _specificity(other) <= _specificity(e):
                continue
            o_req = other.get("requires", {})
            o_fields = set(o_req.get("fields", []))
            o_thresholds = {**o_req.get("min_len", {}), **o_req.get("min_count", {})}
            # `other` outranks e and demands no more than e does, so any payload
            # satisfying e also satisfies other — e can never win.
            if o_fields <= fields and all(
                    o_thresholds.get(k, 0) <= v for k, v in thresholds.items()) \
                    and not (set(o_thresholds) - set(thresholds)) \
                    and not o_req.get("max_count"):
                dead.append(f"{e['id']} (always outranked by {other['id']})")
                break
    return dead


def select(post_type: str, data: Dict[str, Any],
           rng: Optional[random.Random] = None) -> Optional[TemplateChoice]:
    """Pick the best template for this payload. None if the data is unusable."""
    rng = rng or random
    entries = [e for e in load_manifest() if e["post_type"] == post_type]

    if not entries:
        logger.error(f"🚫 No templates registered for post_type '{post_type}'")
        return None

    enabled = [e for e in entries if e.get("enabled", False)]
    qualified = [e for e in enabled if not _unmet(e.get("requires", {}), data)]

    if qualified:
        # Most specific tier wins; weight only breaks ties within it.
        top = max(_specificity(e) for e in qualified)
        tier = [e for e in qualified if _specificity(e) == top]
        chosen = rng.choices(tier, weights=[e.get("weight", 1) for e in tier], k=1)[0]
        reason = (f"most specific of {len(qualified)} qualifying "
                  f"(specificity {top}, tier of {len(tier)})")
        logger.info(f"🎯 {post_type}: {chosen['id']} — {reason}")
        return TemplateChoice(chosen, reason, [e["id"] for e in qualified])

    # Nothing qualified — fall back, but only if the default itself is viable.
    default = next((e for e in entries if e.get("default")), None)
    if default is None:
        logger.error(f"🚫 {post_type}: nothing qualified and no default declared")
        return None

    unmet = _unmet(default.get("requires", {}), data)
    if unmet:
        logger.error(
            f"🚫 {post_type}: nothing qualified AND the default "
            f"'{default['id']}' also fails ({'; '.join(unmet)}). "
            "Refusing to render — the payload is malformed."
        )
        return None

    for e in enabled:
        if e["id"] != default["id"]:
            logger.info(f"   ↳ {e['id']} skipped: {'; '.join(_unmet(e.get('requires', {}), data))}")
    logger.warning(f"⚠️ {post_type}: fell back to default '{default['id']}'")
    return TemplateChoice(default, "default fallback", [default["id"]])
