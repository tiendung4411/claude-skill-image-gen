# Model notes — API Thật (tested 2026-11-20)

Evidence behind the model table in `SKILL.md`. One test prompt per model, so treat this as a strong hint, not a law — re-test when the provider adds models.

## Price & reliability (apithat.dev/pricing, 2026-11-20)

| Model | ₫ / image | Avg latency (site) | Uptime (site) | Our run |
|---|---|---|---|---|
| gpt-image-2 | 187.2 | 29 s | 100 % | 19.7 s |
| gpt-image-2.5-flare | 234 | 50 s | 99.29 % | 22.0 s |
| gpt-image-2.5-sunburst | 234 | 36 s | 100 % | 18.1 s |
| gpt-image-2.6 | 280.8 | 57 s | 97.98 % | 16.8 s |
| gpt-image-2.6-flare | 468 | 113 s | 97.83 % | 15.5 s |
| gpt-image-2.6-sunburst | 468 | 38 s | 100 % | 17.1 s |
| nano-banana-2 (1K) | 257.4 | 16 s | 96.23 % | 11.7 s |
| nano-banana-2-2k | 304.2 | 51 s | 100 % | 22.2 s |
| nano-banana-2-4k | 514.8 | 38 s | 100 % | 32.0 s |

## Test 1 — website hero photo (all 9 models, `--size 1536x1024`)

Prompt: barista pouring latte art, morning window light, chalkboard reading exactly "MORNING BREW", warm cream/espresso palette, **empty left third for a headline**.

| Model | Real size | Format | Text correct | Empty left third | Look |
|---|---|---|---|---|---|
| gpt-image-2 | 1672×941 | PNG 2.0 MB | ✓ | ✓ | warm, polished, golden-hour |
| gpt-image-2.5-flare | 1672×941 | PNG | ✓ | ✓✓ (cleanest) | same family look |
| gpt-image-2.5-sunburst | 1672×941 | PNG | ✓ | ✓✓ | same family look |
| gpt-image-2.6 | 1672×941 | PNG | ✓ | ✓ | same family look |
| gpt-image-2.6-flare | 1672×941 | PNG | ✓ | ✓ | same family look |
| gpt-image-2.6-sunburst | 1672×941 | PNG | ✓ | ✓ | same family look |
| nano-banana-2 | 1264×848 | JPEG 0.7 MB | ✓ | ~ (blurred foreground instead) | natural, candid, real-photo |
| nano-banana-2-2k | 2528×1696 | JPEG 3.1 MB | ✓ | ✗ — left third rendered as a separate panel with a visible seam | natural |
| nano-banana-2-4k | 5056×3392 | JPEG 8.9 MB | ✓ | ✗ — filled with background scene | natural, most detailed |

Takeaways:
- All six GPT variants look nearly the same for this kind of image → pay for the cheap/reliable ones (`gpt-image-2`, `gpt-image-2.5-sunburst`).
- GPT follows **layout instructions** better; nano-banana gives the more **natural photograph**.
- GPT changed 3:2 → 16:9; nano-banana kept 3:2.

## Test 2 — edit (nano-banana-2)

"Turn this cat icon blue, keep everything else identical" on a flat cat icon → recolored cleanly, shapes/eyes/whiskers unchanged, 11.7 s, JPEG 1024×1024.

## Test 3 — transparent background (gpt-image-2)

`--format png --extra '{"background":"transparent"}'` → real RGBA PNG, 61 % fully transparent pixels, all corners alpha 0. Asked 1024×1024, got **1536×1024**.

## Not tested yet

- GPT-model edits on apithat (verified on xpiki only — see below).
- Long text / paragraphs inside images, Vietnamese diacritics in images.
- `quality` parameter differences.

---

# xpiki (api.xpiki.com) — tested 2026-11-20

Available image models (probed with invalid params → 400 `invalid_parameter_for_model` = exists, `model_not_found` = missing):
`gpt-image-2.5-sunburst`, `gpt-image-2.5-flare`, `gpt-image-2.6-sunburst`, `gpt-image-2.6-flare`.
Missing: `gpt-image-2`, `gpt-image-2.6`, all `nano-banana-*`.

| Test | Model | Result |
|---|---|---|
| Icon, `aspect_ratio 1:1` | gpt-image-2.6-sunburst | 1254×1254 PNG, 33 s, 300 000 credits |
| Same coffee hero prompt as above, `--size 1536x1024` → `3:2` | gpt-image-2.5-sunburst | **exactly 1536×1024** PNG, 42 s, 300 000 credits, text correct, left third empty ✓ |
| Edit: "turn this cat icon blue" via `references` (data URL) | gpt-image-2.5-sunburst | clean recolor, shapes unchanged, 1254×1254, 41 s, 300 000 credits |

- Aspect ratios accepted by gpt-image-2.5-sunburst: `1:1 3:2 16:9 21:9 5:4`; rejected: `9:21 1:3`.
- 2.5-sunburst and 2.6-sunburst cost the same credits per image.
- Look is the same GPT-family look as on apithat (warm, polished).
