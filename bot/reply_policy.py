"""Reply control plane.

Decides what rides UNDER a tweet. `template_selector` picks the card; this
picks the replies. Both read a JSON manifest so behaviour is configured rather
than coded.

The problem it solves: every post used to end with the same sentence. One fixed
trailing string on 100% of posts is the clearest machine signature an account
can emit, and it is exactly what automated-behaviour heuristics score against.

Selection is deterministic, driven by a hash of a per-post "slot key":

  1. The slot key hashes to a stable position in [0, 1). If that position falls
     under the post type's link_frequency, this post carries the link.
  2. A second, independently salted hash picks WHICH phrasing, so the choice of
     wording is not correlated with the choice to link at all.
  3. Context sentence and link compose into 0, 1 or 2 replies.

Deterministic beats random here. A random draw clumps — over a few hundred
posts a fair coin will hand you six identical closers in a row more often than
intuition suggests, which is the pattern we are trying not to emit. Hashing
spreads the same overall frequency evenly, and makes every decision
reproducible in a test and explainable in a log line.
"""

import hashlib
import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

POLICY_PATH = Path(__file__).resolve().parent.parent / "config" / "reply_policy.json"

# Salts keep the two decisions independent. Without them, "does this post link?"
# and "which wording?" would be driven by the same bits, so the wording pool
# would only ever surface the entries that happen to sit in the linking half.
_SALT_LINK = "link-or-not"
_SALT_PHRASING = "which-phrasing"


@dataclass
class ReplyPlan:
    """The resolved replies for one tweet, plus why (for logging and tests)."""

    replies: List[str] = field(default_factory=list)
    link_included: bool = False
    reason: str = ""

    @property
    def count(self) -> int:
        return len(self.replies)

    def __repr__(self) -> str:
        return f"<ReplyPlan {self.count} reply(s), link={self.link_included}, {self.reason}>"


@lru_cache(maxsize=1)
def load_policy() -> Dict[str, Any]:
    """Read and sanity-check the policy once per container."""
    if not POLICY_PATH.exists():
        raise FileNotFoundError(f"Reply policy missing: {POLICY_PATH}")

    policy = json.loads(POLICY_PATH.read_text())

    phrasings = policy.get("phrasings", {}).get("link", [])
    if not phrasings:
        raise ValueError("reply_policy.json has no phrasings.link entries")

    # A single phrasing silently reproduces the exact problem this module was
    # written to fix, so refuse it rather than shipping a fixed closer again.
    if len(phrasings) < 2:
        raise ValueError(
            f"reply_policy.json needs at least 2 link phrasings, found {len(phrasings)} — "
            "one fixed closing sentence on every post is the signature we are avoiding"
        )

    freq = policy.get("link_frequency", {})
    for name, value in [("default", freq.get("default"))] + list(freq.get("by_post_type", {}).items()):
        if name.startswith("_"):
            continue
        if value is None or not (0.0 <= float(value) <= 1.0):
            raise ValueError(f"link_frequency '{name}' must be between 0 and 1, got {value!r}")

    return policy


def _unit_hash(salt: str, slot_key: str) -> float:
    """Map a slot key to a stable float in [0, 1)."""
    digest = hashlib.sha256(f"{salt}:{slot_key}".encode()).hexdigest()
    # 12 hex chars is 48 bits — far more resolution than the frequencies need,
    # and well inside float precision.
    return int(digest[:12], 16) / float(1 << 48)


def _link_frequency_for(policy: Dict[str, Any], post_type: str) -> float:
    freq = policy.get("link_frequency", {})
    by_type = {k: v for k, v in freq.get("by_post_type", {}).items() if not k.startswith("_")}
    return float(by_type.get(post_type, freq.get("default", 0.5)))


def plan_replies(
    post_type: str,
    slot_key: str,
    context_reply: Optional[str] = None,
    link_url: Optional[str] = None,
    policy: Optional[Dict[str, Any]] = None,
) -> ReplyPlan:
    """
    Decide the replies for one tweet.

    Args:
        post_type: e.g. 'announcement' — selects the link frequency.
        slot_key: anything stable and unique per post (post id + date works).
            The SAME key always yields the SAME plan, so a retry of a failed
            post does not silently change its shape.
        context_reply: the caption service's factual sentence, if it produced
            one.
        link_url: substituted into {link} in the chosen link phrasing. When
            omitted, the {link} placeholder is dropped rather than posted
            verbatim.
        policy: injected for tests; loads from disk otherwise.

    Returns:
        ReplyPlan with 0, 1 or 2 replies.
    """
    policy = policy or load_policy()

    frequency = _link_frequency_for(policy, post_type)
    position = _unit_hash(_SALT_LINK, slot_key)
    link_due = position < frequency

    context = (context_reply or "").strip()

    # Nothing to say and no link due. Letting the card stand alone is the point:
    # an account that always self-replies is as patterned as one that always
    # closes the same way.
    if not context and not link_due:
        if policy.get("allow_silent", True):
            return ReplyPlan(replies=[], link_included=False,
                             reason=f"no context line, link not due (p={position:.2f} >= {frequency})")
        link_due = True  # allow_silent:false — force the link rather than post bare

    link_text = ""
    if link_due:
        phrasings = policy["phrasings"]["link"]
        idx = int(_unit_hash(_SALT_PHRASING, slot_key) * len(phrasings))
        link_text = phrasings[min(idx, len(phrasings) - 1)]
        # Substitute {link} here so the placeholder is never posted verbatim.
        # With no URL the phrasing still reads cleanly ("Full details here:").
        link_text = link_text.replace("{link}", (link_url or "").strip())
        link_text = " ".join(link_text.split()).rstrip(" :")

    replies = [t for t in (context, link_text) if t]

    max_replies = int(policy.get("max_replies", 2))
    if len(replies) > max_replies:
        # Context is the more valuable of the two; the link is what gets cut.
        replies = replies[:max_replies]
        link_text = "" if link_text not in replies else link_text

    reason = (
        f"context={'yes' if context else 'no'}, "
        f"link={'yes' if link_text else 'no'} (p={position:.2f} vs {frequency})"
    )
    return ReplyPlan(replies=replies, link_included=bool(link_text), reason=reason)
