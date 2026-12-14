# kita-twitter-bot

A generic scheduled social-poster framework — part of **KITA** (Keith's
Information Technology Architecture), a micro-SaaS building-block fleet.

One function, driven by N cron/EventBridge rules each passing
`{"post_type": "<type>"}`, renders a deterministic caption + card image and
posts it (or dry-runs). Deterministic everywhere: the same inputs always
produce the same post, so retries never silently change text and feeds don't
clump.

## What's inside

```
bot/
  handler.py           Entry point: jitter → dispatch → dry-run → error hook.
                       Works as an AWS Lambda handler or a plain function.
  dispatcher.py        Post-type registry, ordered fallback chain, PostingHalted
                       (stops the invocation on account-level refusal instead
                       of burning calls on doomed attempts).
  caption_builder.py   Deterministic template-pool caption engine. No LLM —
                       templates substitute only from the facts dict, so the
                       post can never invent facts the card doesn't have.
  template_selector.py Manifest-driven card-template control plane. Picks the
                       most specific template whose data requirements the
                       payload satisfies; `unreachable()` flags dead config.
  reply_policy.py      Deterministic reply/link control plane. Hash-based link
                       frequency + phrasing rotation (no fixed closers, no
                       clumping). {link} is substituted here — never posted
                       verbatim.
  card_renderer.py     HTML → PNG via Playwright (1200×675). Renders locally;
                       swap the return for an upload call for hosted URLs.
config/
  caption_templates.json   Caption + reply pools per post type (edit freely)
  reply_policy.json        Link frequency, phrasing pools, reply limits
templates/
  manifest.json            Template registry with data requirements
  announcement_card.html   Starter card (paper/dark grounds)
example/
  hello_post.py            Minimal working post service — dry run, prints result
```

## Spin-up

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium        # only needed for card rendering

# 1. Write your post service (see example/hello_post.py):
#    subclass bot.dispatcher.PostService, implement build_facts() and
#    generate_post(), register with Dispatcher.register(MyPost).
# 2. Add caption pools to config/caption_templates.json and card templates
#    to templates/ + templates/manifest.json.
# 3. Dry run:
python example/hello_post.py
# 4. Schedule: one cron/EventBridge rule per post type, each invoking
#    bot.handler.lambda_handler with {"post_type": "<type>"}.
```

## Environment

| Variable | Default | Purpose |
|---|---|---|
| `POST_JITTER_MAX_SECONDS` | `300` | Random pre-post sleep on live runs so machine-precision cron timing isn't a bot fingerprint. Skipped on dry runs. Set `0` to disable. |
| `ENVIRONMENT` | `dev` | `prod` enables the error-notification hook on uncaught exceptions. |

No secrets are read from disk or env by the framework itself. Your
`PostService` receives a `platform_client` you construct (tweepy client,
etc.) — keep credentials in your secret store (SSM/Secrets Manager/env) and
pass the built client in.

## Event contract

```json
{"post_type": "announcement", "dry_run": true, "fallback_enabled": true, "force": false}
```

- `dry_run`: render everything, post nothing. Full content is returned in the
  response body only on dry runs.
- `fallback_enabled`: when the scheduled type has no content, try
  `Dispatcher.FALLBACK_ORDER` before giving up.
- `force`: passed through to your service (e.g. bypass a "already posted"
  guard).

## Extending

- **New post type:** subclass `PostService`, set `post_type`, implement
  `build_facts()` (every value the caption pool, card template and reply
  policy may reference — nothing outside this dict can appear in the post)
  and `generate_post()`. Register it. Add caption pools + a manifest entry.
- **Card templates:** add HTML under `templates/` using `{{variable}}`
  substitution (`{{ground_bg}}`/`{{ground_tx}}` injected from the chosen
  ground). Declare `requires` in `manifest.json` — the selector refuses to
  render a payload that doesn't satisfy them.
- **Reply policy:** tune `link_frequency` per post type in
  `config/reply_policy.json`. `allow_silent: true` lets a post stand alone
  when no link is due — an account that always self-replies is as patterned
  as one that always closes the same way.
- **Error alerts:** implement `_notify_error` in `bot/handler.py` (SES/SNS/
  PagerDuty webhook).

## Design rules baked in

- **Deterministic, not random.** Caption/reply/link/template choices hash a
  stable per-post `slot_key`, so retries render identical text and link
  frequency spreads evenly instead of clumping.
- **Data-fit templates.** The selector only picks templates whose declared
  `requires` the payload satisfies; most-specific wins. Nothing renders with
  blank fields.
- **dry_run everywhere.** Every path renders without posting.
- **Posting halt.** Account-level platform refusal (`PostingHalted`) stops the
  invocation instead of burning one call per doomed attempt.
- **Cost-aware replies.** `link_frequency` is where pay-per-URL-post pricing
  is controlled; set `0` to keep links out of text entirely.
- **Templates can't invent.** Every caption value comes from the facts dict
  the card is built from, so post and image can never disagree.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
If you build on kita-twitter-bot, keep the NOTICE with your copy.

kita-twitter-bot is part of [kita](https://github.com/cunicopia-dev/kita), a kit of small parts for building micro-SaaS.
