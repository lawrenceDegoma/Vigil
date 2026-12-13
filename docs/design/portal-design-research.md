# Portal design research: AI tells and human practice

Gathered 2026-12-12 for the portal redesign (direction B, "Record"). Sources are design blogs,
newsletters and skill files, not controlled studies: treat them as conventions, not findings.
Most "tells" are defaults rather than proof of AI; they read as AI because models pick the most
common option when a prompt leaves a choice open.

## Tells that apply to an app like the portal

**Type and color**
- One default sans (Inter/system) doing every job; no display voice.
- Purple/indigo gradients, glows, gradient text, neon accents at equal volume.
- Dark ground with a single bright accent and nothing else (our Night stand palette sits near
  this; it is the owner's system, so we keep it and earn it with restraint, not decoration).
- Tracked ALL-CAPS eyebrow above every heading; Title Case on buttons and headings.
- Colored dots and left-edge bars that carry no state.

**Shape and spacing**
- One radius and one padding on everything, or two clashing shape languages (sharp tiles next
  to pill buttons).
- Cards in cards; a 1px border doing all the separation; an identical divider under every row.
- Equal spacing everywhere, so nothing reads as a group.

**Components and copy**
- Initials-in-a-circle avatar with no other decision.
- Mixed icon families and stroke weights; emoji as icons.
- Three primary button styles in one product.
- Meta strings joined with middle dots ("A · B · C"); "→" appended to links.
- Helper paragraphs under headings; hedged, polite microcopy; vague labels.

**States and motion**
- Happy path only: no designed empty, loading, offline or error states.
- Spinners or "Loading…" instead of skeletons shaped like the content.
- Everything fades up on scroll; pulsing elements with no meaning; slow default easing.
- Everything visible at once, with no progressive disclosure.

## Practices that read as human-designed

- **One value per axis.** One radius family, one icon family and stroke, one control height
  per tier, one easing. A mixed axis is a bug. Nested radius = outer radius minus padding.
- **Grouping by proximity.** Space between groups clearly larger than space inside a group
  (for example 8–12 px inside, 40–64 px between). Use space before reaching for a line or a box.
- **Hierarchy by weight and size,** sentence case, one display treatment used on purpose.
- **Color by meaning.** One accent for "needs you"; status never by color alone (shape or word too).
- **Designed unhappy paths.** Empty states that say what's next in one line; errors in plain
  words; skeletons shaped like the incoming content; offline and paused states.
- **Progressive disclosure.** Show what this moment needs; the rest one tap away.
- **Motion only for change:** 100–150 ms for routine feedback, 200–300 ms for bigger
  transitions; transform and opacity only; respect reduced motion.
- **Specific content:** real names, real times, the product's own words.
- **Look at it.** Check where the eye lands first and how it feels on a small screen.

## What this means for Vigil (direction B)

Already fixed in the B mock: skeletons, no all-caps eyebrows, no dot-joined strings, no helper
paragraphs. Still present and worth answering:
- Shape: 28 px pills beside 6 px tiles and inputs.
- A hairline under every list row and timeline item.
- The "A" initials avatar.
- Similar spacing inside and between groups on the alert page.
- No designed empty or offline home in B yet.

## Sources

- [925 Studios: AI slop web design guide](https://www.925studios.co/blog/ai-slop-web-design-guide)
- [The Fountain Institute: signs of a vibe-coded UI](https://www.thefountaininstitute.com/blog/signs-vibe-coded-ui)
- [Kosta Canatselis: Spot the slop](https://world.hey.com/kostac/spot-the-slop-a-ui-designer-s-guide-to-fixing-ai-defaults-4c448c9c)
- [Anti AI slop ban list (ux-skill wiki)](https://github.com/Laith0003/ux-skill/wiki/Anti-AI-slop-ban-list.md)
- [dev.to: why AI-generated UIs look off](https://dev.to/kiwibreaksme/why-ai-generated-uis-look-off-and-the-one-principle-that-fixes-it-4j20)
- [dev.to: blame Tailwind's indigo-500](https://dev.to/alanwest/why-every-ai-built-website-looks-the-same-blame-tailwinds-indigo-500-3h2p)
- [Cerebras: generating beautiful UIs](https://cerebras.ai/blog/generating-beautiful-uis)
- [Search Engine Journal: common AI website mistakes](https://searchenginejournal.com/7-common-ai-website-mistakes-that-are-easy-to-avoid/574196/)
- [SaaS UI: activity feed and audit log patterns](https://www.saasui.design/blog/saas-activity-feed-audit-log-ux-patterns)
- [Eleken: timeline UI design](https://eleken.co/blog-posts/timeline-ui-design)

Two pages could not be read (uxdesign.cc "AI design isn't ugly, it's fluent": 403; the
Impeccable anti-patterns page: 410), so nothing here comes from them.
