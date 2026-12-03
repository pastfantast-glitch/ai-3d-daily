# Focused news and tool tracking

Status as of 2026-12-03: the owner requested restoring the pre-rollout collection
and admin settings from commit `25f4f746fc5d0ad87b5b6c2145b4d43f9724979e`.
The live settings again use the original sources and six navigation categories;
the tracking editor was removed from the owner UI. The implementation below is
retained for immutable published snapshots and already approved reserve evidence.
Do not re-enable the focused configuration as a repair or scheduled task.
Published articles, receipts, saved layouts and publication-verification fixes
remain intact. The old pending draft is not restored.

The owner approved the following rollout on 2026-12-02. During that rollout it
replaced broad daily filling; frozen editions keep their own collection snapshot.

## Configuration and graph

The focused configuration activated four news sources: 80 Level, CG Channel,
CGWORLD and 3D人. Blender developer news supplements tool tracking. Unreal official remains paused after a 403 preview; the four publications supply Unreal coverage. Other
sources and previous categories remain stored, paused; no published articles are
deleted. Three enabled graph categories expose the `tracking` rule in the inline
inspector. Sources connect to these categories through the existing graph.

Each rule contains mode (`news` / `tool`), subject aliases, event keywords and a
source-date lookback. Subject alternatives form one OR group; event alternatives
form another. Both groups must match for tools. News may omit subjects but must
match an event. Exclusions and production relevance still apply. Rules are only
candidate filters, never evidence approval. URLs added manually do not bypass
admission or authorize publication.

Morning news uses yesterday through the current Taipei collection date, inclusive,
because the existing evidence extractor records calendar dates, not reliable UTC
publication instants. This is **not** a rolling 24-hour claim. News does not expand
its window to fill a quota. Tool tutorials and updates stay within the configured
days and the existing 12-calendar-month bound. Unknown/future dates fail closed.

The UI keeps layout saving independent from collection settings. Rule changes use
the existing draft → validation → activation protocol, affect the next Collector,
and do not dispatch a writer. New module deployment must include the shared
`tracking-rules.mjs` imported by `category-model.mjs` in the Supabase bundle.

## Editorial and release contract

For a snapshot whose enabled categories all use explicit tracking rules, 1–30
qualified articles can publish. Thirty is a cap, not a target; zero creates no
empty edition or DONE. Existing non-tracking snapshots retain their original
20/low-volume gates. All evidence, reader quality, three supported angles, identity,
coverage audit, visual QA, single writer, Pages QA and strict receipt checks remain.

The reviewer must use `content_kind=news` only for a genuinely new event supported
by the source; a recently posted introduction to an old product is not news.
Production breakdowns are `practice`; older references keep their required label.
After review, Collector removes news-only routes from non-news copy. Such content
can survive only when it independently meets a configured tool route. Publisher
rechecks route/date/kind against the immutable collection snapshot. News can expire
while awaiting review; it is not redated or silently moved into another stream.

Approved surplus remains in the existing reserve. Every later use re-fetches the
source and reapplies the current tracking window, quality and dedupe checks. Old
reserve is neither deleted nor guaranteed eligible under the narrower scope.

## Verification

`scripts/test_tracking_rules.py` checks grouped matching, date boundaries,
source exclusions, daily five-source coverage, reviewed news classification,
small/empty editions and unchanged archive behavior. `tracking-rules.test.mjs`
checks graph round trips, server validation and prevention of old-article relabeling.
Existing graph/selection, source, editorial, handoff, historical replay and release
preflight checks remain required. A source trial after DONE is evidence-only; it
must not be reported as a second successful edition or as a new-policy publish.

Unreal 官方 RSS 於 2026-12-02 試讀回傳 403，維持暫停；Unreal 追蹤先由四個新聞站供稿。Blender 官方入口使用可讀的 code.blender.org，移除回傳 403 的新聞入口。

### Receipt-lag regression

On 2026-12-03 a two-article focused edition passed rendering and public-content
verification, but the Publisher timed out observing the Pages run. The successful
Pages run alone did not create DONE. CI subsequently replayed the older
latest-success date into the homepage while checking the newer canonical dataset.
Preflight now uses the latest canonical date (including an unfinished candidate)
and still runs the full prepare, visual and historical gates in isolation.
Pages waiting also checks the bounded recent-run list when the SHA-filtered query
has no match, retaining exact workflow-name/SHA matching and completion checks.
`scripts/test_release_verification.py` covers receipt lag, dynamic-run lookup,
wrong commits/workflows, failed attempts and malformed responses. This fallback
does not prove why GitHub's earlier query did not observe the deployment.
