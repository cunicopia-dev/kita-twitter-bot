"""Deterministic caption builder. No LLM.

Replaces LLM caption generation. The model's only real job was choosing which
fact was the interesting one, and it could not do that without also inventing
things: six real generations produced four factual errors that all passed
validation — a fabricated date, invented names, an invented history, and a
direction inversion. The fact-check verified numbers; names, directions,
dates and comparative claims were never checked at all.

A template cannot invent. Every value is substituted from the same facts dict
the card is built from, so the post and the image can never disagree. It is
also free, and it removes an external dependency from the posting path.

Variety comes from pool size and rotation rather than from generation:

  1. The template is chosen by hashing the post's slot key, the same approach
     as config/reply_policy.json — hashing spreads selection evenly, where a
     random draw clumps and repeats.
  2. Caption and reply are salted independently, so the pairing varies too and
     the same caption does not always arrive with the same reply.
  3. A template whose placeholders are not all present in the facts is skipped,
     so a post can never render with a blank in it.
"""

import hashlib
import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

TEMPLATES_PATH = Path(__file__).resolve().parent.parent / "config" / "caption_templates.json"

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


@lru_cache(maxsize=1)
def load_templates() -> Dict[str, Any]:
    """Read and sanity-check the pools once per container."""
    if not TEMPLATES_PATH.exists():
        raise FileNotFoundError(f"Tweet templates missing: {TEMPLATES_PATH}")
    data = json.loads(TEMPLATES_PATH.read_text()).get("post_types", {})

    for post_type, cfg in data.items():
        caps = cfg.get("captions") or []
        if len(caps) < 2:
            # One template is not a pool; it is a fixed string, which is the
            # signature problem the rotation exists to avoid.
            raise ValueError(
                f"'{post_type}' needs at least 2 caption templates, found {len(caps)}")
        for t in caps:
            if "$" in t or "#" in t:
                raise ValueError(
                    f"'{post_type}' template writes its own tag: {t!r}. "
                    "Cashtags and hashtags are appended by code.")
    return data


def _pick(items: List[str], salt: str, slot_key: str) -> str:
    """Stable choice from a list. Same key, same pick — so a retry of a failed
    post produces the same text rather than silently changing it."""
    idx = int(hashlib.sha256(f"{salt}:{slot_key}".encode()).hexdigest()[:12], 16) % len(items)
    return items[idx]


def _renderable(template: str, facts: Dict[str, Any]) -> bool:
    """True when every placeholder has a non-empty value."""
    for key in _PLACEHOLDER.findall(template):
        value = facts.get(key)
        if value is None or str(value).strip() == "":
            return False
    return True


def _render(template: str, facts: Dict[str, Any]) -> str:
    out = template
    for key in _PLACEHOLDER.findall(template):
        out = out.replace("{" + key + "}", str(facts[key]).strip())
    out = re.sub(r"\s{2,}", " ", out).strip()
    # Substituted values are not sentences — a headline fact arrives with no
    # terminal punctuation, so a template ending in {headline} would post
    # without a full stop. Add one unless the text already ends in punctuation.
    if out and out[-1] not in ".!?:":
        out += "."
    # A headline can also arrive already punctuated mid-template; collapse the
    # double stop that creates.
    return re.sub(r"([.!?])\1+", r"\1", out)


def build(post_type: str, facts: Dict[str, Any], slot_key: str,
          max_chars: int = 260) -> Optional[Tuple[str, str]]:
    """
    Return (caption, reply) for a post, or None when nothing can render.

    `reply` is "" when the post type has no reply pool or none of its replies
    can render from these facts — the reply policy then decides whether the
    link rides alone.
    """
    try:
        pools = load_templates().get(post_type)
    except Exception as e:
        logger.error(f"❌ Tweet templates unavailable: {e}")
        return None
    if not pools:
        logger.warning(f"⚠️ No caption templates for post type '{post_type}'")
        return None

    usable = [t for t in pools.get("captions", []) if _renderable(t, facts)]
    # Length is checked against the rendered text, not the template, since a
    # long company name is what pushes a caption over.
    usable = [t for t in usable if len(_render(t, facts)) <= max_chars]
    if not usable:
        logger.warning(
            f"⚠️ No renderable caption template for '{post_type}' — "
            f"facts present: {sorted(k for k, v in facts.items() if v)}")
        return None

    caption = _render(_pick(usable, "caption", slot_key), facts)

    reply = ""
    reply_pool = [t for t in pools.get("replies", []) if _renderable(t, facts)]
    reply_pool = [t for t in reply_pool if len(_render(t, facts)) <= 200]
    if reply_pool:
        reply = _render(_pick(reply_pool, "reply", slot_key), facts)

    logger.info(f"📝 Caption built from template pool ({len(usable)} usable): {caption[:80]}")
    return caption, reply
