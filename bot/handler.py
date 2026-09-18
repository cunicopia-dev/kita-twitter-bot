"""
kita-twitter-bot: generic scheduled-poster framework (AWS Lambda style).

One function driven by N cron/EventBridge rules, each rule passing
{"post_type": "<type>"} so posting is deterministic and time-based rather
than probabilistic.

Event contract:
    {"post_type": "announcement", "dry_run": true|false, "fallback_enabled": true|false}

Pattern preserved:
- EventBridge-per-post-type schedules (each rule passes its own post_type).
- dry_run mode: render everything, post nothing.
- Posting jitter: random sleep before the live call so machine-precision cron
  timing isn't a bot fingerprint.
- Dispatcher with fallback chain: if the scheduled post type has no content,
  try other types rather than posting low-value filler (or skipping — your call).
- Prod-only error notification hook on uncaught exceptions.
- Connection cleanup in finally.

Finance-specific code was NOT included — post-type services are
domain-specific. You plug your own PostService classes into the registry in
bot/dispatcher.py. See example/hello_post.py for a minimal one.
"""
import json
import logging
import os
import random
import time
from typing import Any, Dict

from .dispatcher import Dispatcher

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logging.getLogger().setLevel(logging.INFO)  # Lambda ignores basicConfig after its own handler
logger = logging.getLogger(__name__)


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    try:
        logger.info("🚀 Scheduled poster started")
        logger.info(f"📥 Event: {json.dumps(event, default=str)}")

        post_type = event.get("post_type")
        dry_run = bool(event.get("dry_run", False))
        fallback_enabled = bool(event.get("fallback_enabled", True))
        force = bool(event.get("force", False))

        # Posting jitter — skip for dry runs.
        if not dry_run:
            jitter_max = int(os.environ.get("POST_JITTER_MAX_SECONDS", "300"))
            if jitter_max > 0:
                delay = random.uniform(0, jitter_max)
                logger.info(f"⏲️ Posting jitter: sleeping {delay:.0f}s")
                time.sleep(delay)

        if dry_run:
            logger.info("🧪 DRY RUN MODE — nothing will be posted")

        dispatcher = Dispatcher()
        result = dispatcher.generate_and_post(
            post_type=post_type, dry_run=dry_run,
            fallback_enabled=fallback_enabled, force=force,
        )

        if result.get("success"):
            logger.info(f"✅ SUCCESS: {result.get('message', 'posted')}")
        else:
            logger.error(f"❌ FAILED: {result.get('message', 'unknown error')}")

        return {
            "statusCode": 200 if result["success"] else 500,
            "body": json.dumps({
                "success": result["success"],
                "message": result.get("message", "done"),
                "post_id": result.get("post_id"),
                "post_type": result.get("post_type"),
                "dry_run": dry_run,
                # Full content only on dry runs — live posts just get a preview.
                "content": result.get("content") if dry_run else None,
            }, default=str),
        }

    except Exception as e:
        import traceback
        logger.error(f"💥 Lambda execution failed: {e}", exc_info=True)
        if os.environ.get("ENVIRONMENT", "dev") == "prod" and not event.get("dry_run", False):
            _notify_error(e, traceback.format_exc())
        return {
            "statusCode": 500,
            "body": json.dumps({"success": False,
                                "message": f"Lambda failed: {e}"}),
        }


def _notify_error(exc: Exception, details: str) -> None:
    """Prod error notification hook — wire to your alerting (SES/SNS/PagerDuty)."""
    logger.warning(f"⚠️ Error notification stub: {exc}")


if __name__ == "__main__":
    # Local dry-run test harness: iterate every registered post type.
    for pt in Dispatcher.valid_post_types():
        print(f"\n--- dry run: {pt} ---")
        print(json.dumps(lambda_handler({"post_type": pt, "dry_run": True}, {}), indent=2))
