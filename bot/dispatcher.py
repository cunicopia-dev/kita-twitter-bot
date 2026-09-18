"""
Post-type dispatcher.

Routes a scheduled event to the right post service, with a fallback chain and
an account-level halt that stops the whole invocation instead of burning money
on doomed attempts.

Register your own services by subclassing PostService and adding them to
REGISTRY. Post-type services are domain-specific — this repo ships one
generic example in example/hello_post.py; write one per post type your bot
emits.
"""
import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)


class PostingHalted(Exception):
    """The platform refused the post for an account-level reason (429/401/...).

    Every remaining post type would fail the same way, so the dispatcher
    catches this and stops — instead of rendering cards and uploading media
    per doomed attempt.
    """
    def __init__(self, status: int, detail: str):
        super().__init__(f"Posting halted — platform API {status}: {detail}")
        self.status = status
        self.detail = detail


class PostService:
    """Contract every post-type service implements."""

    post_type = "base"  # override

    def __init__(self, platform_client, environment: str = "dev"):
        self.platform_client = platform_client
        self.environment = environment

    def has_content(self, dry_run: bool = False) -> bool:
        """Availability check — run BEFORE rendering, so 'no data' exits fast."""
        return True

    def build_facts(self) -> Dict[str, Any]:
        """Return the facts dict: every value the caption pool, card template
        and reply policy may reference. Nothing outside this dict can appear
        in the post — template substitution cannot invent."""
        raise NotImplementedError

    def generate_post(self, dry_run: bool = False, force: bool = False) -> Dict[str, Any]:
        raise NotImplementedError


class Dispatcher:
    REGISTRY: Dict[str, type] = {}  # post_type -> PostService subclass

    # Ordered fallback when the scheduled type has no content. Deliberately
    # excludes the lowest-value type (original: 'general'); if your filler
    # type is cheap, add it at the end.
    FALLBACK_ORDER = ["announcement", "reminder"]

    @classmethod
    def register(cls, service_cls: type) -> None:
        cls.REGISTRY[service_cls.post_type] = service_cls

    @classmethod
    def valid_post_types(cls):
        return set(cls.REGISTRY)

    def __init__(self, platform_client=None, environment: str = "dev"):
        self.platform_client = platform_client
        self.environment = environment

    def _service_for(self, post_type: str) -> PostService:
        try:
            return self.REGISTRY[post_type](self.platform_client, self.environment)
        except KeyError:
            raise ValueError(f"Invalid post_type: {post_type}. "
                             f"Valid: {sorted(self.REGISTRY)}")

    def generate_and_post(self, post_type: str = None, dry_run: bool = False,
                          fallback_enabled: bool = True, force: bool = False) -> Dict[str, Any]:
        if not post_type:
            logger.warning("⚠️ No post_type specified, defaulting to first registered")
            post_type = next(iter(self.REGISTRY), None)
        if post_type not in self.REGISTRY:
            return {"success": False, "message": f"Invalid post_type: {post_type}",
                    "post_type": post_type, "dry_run": dry_run}

        logger.info(f"🎯 Scheduled post type: {post_type}")
        try:
            result = self._service_for(post_type).generate_post(dry_run=dry_run, force=force)
            if not result.get("success") and fallback_enabled:
                logger.info(f"⚠️ {post_type} unavailable, trying fallback...")
                result = self._try_fallback(post_type, dry_run)
        except PostingHalted as halt:
            logger.error(f"🛑 Invocation halted: {halt}")
            return {"success": False, "halted": True, "message": str(halt),
                    "post_type": post_type, "dry_run": dry_run}

        result["post_type"] = result.get("post_type", post_type)
        result["scheduled_type"] = post_type
        result["dry_run"] = dry_run
        return result

    def _try_fallback(self, failed_type: str, dry_run: bool) -> Dict[str, Any]:
        for fallback in self.FALLBACK_ORDER:
            if fallback == failed_type or fallback not in self.REGISTRY:
                continue
            logger.info(f"🔄 Trying fallback: {fallback}")
            result = self._service_for(fallback).generate_post(dry_run=dry_run)
            if result.get("success"):
                result["fallback_from"] = failed_type
                return result
        logger.warning("⚠️ All fallback post types exhausted, skipping post")
        return {"success": False,
                "message": "All post types exhausted — no content available",
                "fallback_from": failed_type}
