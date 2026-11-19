---
name: image-gen
description: Generate or edit real raster images through the user's own OpenAI-compatible image API. Use whenever a website, landing page, app UI, mobile screen, logo, brand kit, icon, favicon concept, hero image, illustration, background, product mockup, avatar, OG/social image or any other visual asset needs an actual image instead of a placeholder, a stock URL or a gray box. Also the image engine for imagegen-frontend-web, imagegen-frontend-mobile and brandkit whenever they say "generate an image".
---

# image-gen — the user's own image API

The tool is a stdlib-only Python CLI (no pip install needed). Always call it **exactly** like this (the `~` form matches the user's permission allow-rules, so it runs without a prompt):

```
python3 ~/.claude/skills/image-gen/scripts/imagegen.py <command> ...
```

| Command | Use |
|---|---|
| `generate "<prompt>" -o <path> [--size WxH] [--format webp] [--quality q] [-n N] [--model m] [--extra '{json}']` | text → image |
| `edit "<prompt>" --image <in.png> [--image ref2.png] [--mask m.png] -o <path>` | change/restyle an existing image, use references |
| `check` | show config (key masked) and list the provider's image models |
| `setup` | interactive config — **the user runs this in their own terminal**, never you |

Long prompt: write it to a temp file and pass `--prompt-file <file>` (avoids shell-quoting bugs).
Output is JSON on stdout: `{"ok": true, "files": [...], "dimensions": ["1672x941"], "seconds": 42.1}` or `{"ok": false, "error": "..."}`.

**Calls are slow (1–5 min, 4K longer).** Run the Bash call with `timeout: 600000`. When you need several independent images, start them as background Bash commands in parallel instead of one after another.

## Rules

1. **Never print, echo or write the API key, and don't read the config file.** It lives in `~/.config/imagegen/config.json` (chmod 600) or env `IMAGEGEN_API_KEY`. If the CLI says config is missing, tell the user to run `python3 ~/.claude/skills/image-gen/scripts/imagegen.py setup` in their terminal.
2. **NEVER auto-retry after a timeout, HTTP 524/502/504 or a dropped connection.** The image may still be generating and is already billed; a retry creates and bills a new one. Report it and ask the user.
3. **Save into the project**, not the cwd root: `public/images/`, `src/assets/`, `assets/images/`, `static/img/` — whichever the project already uses. Kebab-case, descriptive names (`hero-coffee-roastery.webp`, not `image1.png`). Wire the image into the code (`<img>`/`next/image`/`Image.asset`) with real `alt` text and the **real** size reported in the JSON (it can differ from the requested size).
4. **Look at every result** with the Read tool before using it. If it misses the brief (wrong subject, garbled text, bad crop, off-palette), refine the prompt and regenerate — max 3 attempts per asset, then show the user the best one and say what's off. (Quality re-tries are fine; rule 2 is about failed requests.)
5. **Cost awareness:** each call costs money. Default `-n 1`. Generate variants (`-n 3`) only when the user is choosing a direction (logo concepts, hero mood). Don't regenerate assets that already exist unless asked.
6. **Web performance:** photos/illustrations for websites → `--format webp -o name.webp`. Keep `png` for anything needing transparency or crisp flat graphics.
7. On `HTTP 400` about a parameter (`quality`, `size`, `output_format`…), drop or change that parameter and retry once; report the provider's limits to the user.

## Choosing the model — decide BEFORE every call

Walk this list top to bottom and take the **first** row that matches. Pass it with `--model`. (Prices in VND per image, API Thật, Nov 2026. Evidence and details: `MODELS.md` next to this file.)

| # | The asset is… | Model | ₫ | Why |
|---|---|---|---|---|
| 1 | **Editing an existing image** where the subject must stay the same (recolor, swap background, small fix, variant of an earlier image) | `nano-banana-2` (`edit`) | 257 | Fast (~12 s) and kept the subject pixel-faithful in testing |
| 2 | Needs a **transparent background** (logo concept, icon, sticker, cut-out product, UI illustration to place on any bg) | `gpt-image-2` + `--format png --extra '{"background":"transparent"}'` | 187 | Real RGBA alpha verified. Nano-banana returns JPEG only — no alpha |
| 3 | **Natural photo of real life** — people, food, interiors, lifestyle, "real stock photo" feel, should NOT look AI-glossy | `nano-banana-2` | 257 | Most natural, candid photography. Honors the requested aspect ratio. Small JPEG files |
| 4 | Same as 3 but a **big full-bleed hero / retina** image | `nano-banana-2-2k` | 304 | 2528×1696 real pixels |
| 5 | **Print / billboard / very large display** only | `nano-banana-2-4k` | 515 | 5056×3392, ~9 MB — never ship this raw to a website |
| 6 | **Bulk drafts**: many variants, mood exploration, placeholders, quick tries before a final | `gpt-image-2` | 187 | Cheapest; quality was nearly identical to newer GPT models in testing |
| 7 | **Everything else** — website heroes & section images where layout matters (empty space for headline, subject placement), illustrations, flat/vector styles, UI mockups, short text in the image | `gpt-image-2.5-sunburst` (**default**) | 234 | Best at following composition instructions; renders short text correctly |
| 8 | Result of row 6/7 still off **after 2 prompt refinements**, or the user asks for top quality | `gpt-image-2.6-sunburst` | 468 | Escalation tier — only when the cheaper one demonstrably failed |

**Don't use:** `gpt-image-2.5-flare` and `gpt-image-2.6-flare` (same price as their `sunburst` twins but slower on average and lower uptime; 2.6-flare averages ~113 s), `gpt-image-2.6` (no advantage observed over 2.5-sunburst), `grok-imagine-*` (video models).

**Consistency rule:** all images of one set (one website, one brand kit, one app) use **the same model and a shared style line** in the prompt. Don't mix GPT and nano-banana in one set; they have visibly different looks (GPT: warm, polished, slightly illustrated; nano-banana: documentary/candid photo).

**Tell the user** which model you picked and why in one short line when it isn't the default (e.g. "nano-banana-2 for a natural food photo").

## Size & aspect ratio

| Asset | `--size` |
|---|---|
| Hero / banner / OG image / section background | `1536x1024` (landscape) |
| Mobile screen, story, poster | `1024x1536` (portrait) |
| Logo concept, icon, avatar, product shot, square card | `1024x1024` |

The provider does **not** always return the size you ask for — the JSON `dimensions` field has the real pixel size of each file. Seen in testing: GPT models return **16:9 (1672×941)** for `1536x1024`, ~1254×1254 for `1024x1024`, and may ignore `size` entirely with a transparent background; nano-banana keeps the requested aspect ratio. Always set `width`/`height` from `dimensions` and use `object-fit: cover` (or `next/image` with `fill`) when the slot has a fixed ratio.

## Writing prompts that work

Write in **English**, in this order: subject → setting → composition/camera → lighting → style/medium → palette → mood → constraints.

- Pull the palette and mood from the project's design tokens / brand (CSS variables, Tailwind config, `brand.md`, `MOTION.md`) so images match the UI.
- Say what the image is *for*: "wide website hero background, subject on the right third, calm empty area on the left for headline text".
- Add `no text, no letters, no watermark` unless text is wanted. Put headlines in HTML, not in the image.
- For a set of images (all sections of one site), reuse one shared style line in every prompt for consistency.
- Transparent background: see model table row 2. Also say "isolated object" in the prompt.

## Logos & brand marks

Image models produce raster drafts with unreliable lettering — **never ship a generated PNG as the final logo**.
1. Generate 3–4 concept directions, "flat vector logo mark, simple geometric, no text, centered, white background".
2. Read them, pick/let the user pick a direction.
3. Rebuild the chosen mark as clean SVG by hand (use the `logo-design` skill if available), typeset the wordmark with a real font.
4. Keep the PNG concepts in `design/concepts/` as reference, not in production assets.

## Edits & iteration

- Restyle / extend an existing asset: `edit "<what to change>" --image current.png -o current-v2.png`.
- Keep a character/product consistent across images: pass the earlier image as `--image` reference (repeat `--image` for several).
- Mask edits: mask PNG same size as the image; transparent pixels = area to repaint.
- If the provider returns 404/405 on edits, fall back to `generate` with a more detailed prompt and tell the user.

## Troubleshooting

- `Missing config` → user runs `setup` (rule 1).
- `HTTP 401/403` with a JSON body → key wrong or expired; ask the user to re-run `setup`.
- `HTTP 403` with an **HTML** body (Cloudflare / "Just a moment…") → WAF blocking the client, not a key problem; tell the user.
- `HTTP 404` on `/images/generations` → base URL probably missing `/v1`.
- `HTTP 429` → rate limit / quota; report to the user.
- Timeout / 524 → rule 2. Do not retry.

## Provider notes (API Thật — apithat.dev)

- Base URL for images: `https://api.apithat.dev/v1` (no Cloudflare, no 524 cut-off). `https://apithat.dev/v1` cuts non-stream requests at ~2 min and loses the image — don't use it for images.
- Never send `stream: true`. Results come back as base64 (~5 MB per 1.5 MP image); the provider does not store images, so the saved file is the only copy.
- GPT models return PNG (~2 MB at 1672×941); nano-banana returns JPEG regardless of the `-o` extension (the CLI renames the file and says so in `notes`).
- Model list changes over time: run `check`. If a model from the table above disappears, fall back to the default and tell the user.
