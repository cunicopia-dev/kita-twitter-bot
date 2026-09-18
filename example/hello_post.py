"""
Minimal working example: a generic 'announcement' post service.

Run:  python example/hello_post.py
It builds facts, picks a card template, builds the caption, plans replies,
renders the card PNG, and prints the dry-run result. Swap MockClient for your
real platform client and the MockFacts for your data source.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.dispatcher import Dispatcher, PostService
from bot.caption_builder import build
from bot.template_selector import select
from bot.reply_policy import plan_replies
from bot.card_renderer import CardRenderer


class MockClient:
    """Stand-in for a platform API client (tweepy.Client etc.)."""
    def post(self, text, media_ids=None, in_reply_to=None):
        return {"id": "mock-123"}


class AnnouncementPost(PostService):
    post_type = "announcement"

    def build_facts(self):
        # Replace with your data source: DB query, API call, queue read.
        return {
            "title": "Kit v1 is live",
            "detail": "A reusable scheduled-poster skeleton extracted from a "
                      "production bot — dispatcher, caption pools, template "
                      "control plane, and card renderer.",
            "eyebrow": "ANNOUNCEMENT",
            "footer": "example.com",
            "link": "https://example.com/kit",
            "slot_key": "announcement-2026-09-17",
        }

    def generate_post(self, dry_run: bool = False, force: bool = False):
        facts = self.build_facts()
        slot_key = facts.pop("slot_key")

        choice = select(self.post_type, facts)
        if not choice:
            return {"success": False, "message": "no template qualified"}

        built = build(self.post_type, facts, slot_key)
        if not built:
            return {"success": False, "message": "no caption renderable"}
        caption, context_reply = built

        plan = plan_replies(self.post_type, slot_key,
                            context_reply=context_reply,
                            link_url=facts.get("link"))

        card = CardRenderer().render(
            choice.file, facts,
            ground=(choice.entry.get("grounds") or ["paper"])[0],
        )

        content = {"caption": caption, "replies": plan.replies, "card": card,
                   "template": choice.id}
        if dry_run:
            return {"success": True, "message": "dry run — nothing posted",
                    "post_type": self.post_type, "content": content}

        posted = self.platform_client.post(
            caption, media_ids=[card]) if self.platform_client else {"id": "n/a"}
        return {"success": True, "message": "posted",
                "post_id": posted["id"], "post_type": self.post_type,
                "content": {"caption": caption}}


def main():
    Dispatcher.register(AnnouncementPost)
    svc = AnnouncementPost(MockClient())
    result = svc.generate_post(dry_run=True)
    print(json.dumps(result, indent=2, default=str))
    # Expected: success, caption built from the template pool, 0-2 replies
    # planned, and a PNG card at the printed path. Open it to eyeball the layout.


if __name__ == "__main__":
    main()
