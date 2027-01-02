# `bot-avatar` Builder (`webxdc-native`)

Two workflows for transparent animated `.avatar.xdc` packs (`webxdc-native` `bot-avatar` v1):

1. **Procedural minimalist companions (`generate-bot-avatar.py`)** — deterministic flat-geometric vector companions (including animal rigs: `wolf`, `fox`, `rabbit`, `goat`, plus `orb`, `squircle`, `pill`, `drop`, `hex`, `cloud`) in 3 modes:
   - `--mode lottie` (**default**): 60 fps vector Lottie `.tgs` pack (`~45-70 KB` total, ThorVG-native, zero RAM bloat, crisp at any Retina scale)
   - `--mode webp`: animated WebP fallback (15–25 fps, for raster/illustrated art)
   - `--mode static`: 512px `poster.png` + `flat.png`
   - `--style flat` (**default**, pure flat solid colors) or `--style shaded` (2.5D/3D studio-lit gradient + rim light for non-animal shapes)
   ```sh
   uv run tools/bot-avatar/generate-bot-avatar.py --shape wolf --color "#7C8492" --rev 1 --out ./wolf.avatar.xdc
   uv run tools/bot-avatar/generate-bot-avatar.py --shape goat --color "#6B7B8C" --rev 1 --out ./goat.avatar.xdc
   uv run tools/bot-avatar/generate-bot-avatar.py --preset emerald --shape squircle --rev 1 --out ./bot.avatar.xdc
   uv run tools/bot-avatar/generate-bot-avatar.py --preset violet --shape pill --mode static --out ./bot-static
   ```
2. **Illustrated / video-model packs (`build-bot-avatar.py`)** — model-agnostic builder for video-generated characters.

## Video-model workflow: Bold 2D Comic + Animated WebP (`< 1 MB`)

This is the fastest, cheapest, and cleanest default path: **~950 KB total** for 6 full 4-second states (single format across iOS, macOS, Android, and Web — no `AVPlayer`, no dual `.mov`/`.webm` codecs, zero Dark Mode halos).

1. **Base portrait** (1:1 floating bust on flat light studio backdrop `#F2F4F7`):
   - **Nano Banana**, **OpenAI `gpt-image`**, or **Gemini image models**
   - Bold closed dark comic ink outlines + flat cel-shading + high-contrast silhouette so it reads clearly at 44pt (chat list) and 74pt (chat header)
2. **State clips** (`idle`, `thinking`, `working`, `waiting_for_user`, `done`, `error`):
   - **Local / $0:** **LTX-2.3 distilled** (`512x512`, `97` frames = 4.0s at 24fps, `--image == --end-image`)
   - **Cloud:** **Google `Veo 3.1`** (first + last frame), **Google Flow `Omni 1.2 Flash`**, or **Kling** (start + end frame)
3. **Pack with exterior flood-fill matting (`--format webp --matte flood`):**
   - Exterior flood-fill from the image borders cannot cross a closed comic outline, so interior white collars/shirts stay 100% opaque (unlike neural matting, which can punch transparent holes in white shirts against `#F2F4F7`).
   - Built-in largest-connected-component filtering removes 100% of stray floating background specks.

## Acting, prompting & QA rules

- **Always set Start Frame = End Frame = your neutral base portrait** and keep each clip intact so loops and state handoffs have zero pose jump.
- **Lock the camera explicitly** (`"locked stationary camera at exact fixed framing, constant character size with zero zoom"`).
- **Pure facial, eye, eyebrow, ear, and head-tilt acting only** — and **never mention "hands", "paws", or "arms" even negatively** in diffusion prompts (negated nouns often trigger hallucinated hands entering the frame).
- **No audio track (`-an`)** — clients reject video clips carrying audio tracks.
- **Keep `manifest.toml` named `"Bot Avatar"`** (`--name "Bot Avatar"`, the default) so Digues's Notification Service Extension recognizes pre-messages (> 140 KB) as silent packs and suppresses mobile notifications.
- **Keep 6-state WebP packs at `160x160` and `<= 24` frames** so total decoded RGBA RAM stays under Digues's `16 MiB` client limit (`6 × 24 × 160 × 160 × 4 ≈ 14.2 MiB`), and use `poster.png` + `flat.png` for universal Delta Chat `selfavatar` compatibility.
- **Audit all 24 frames per state on a dark background (`#14171C`)** before publishing to catch shirt/tie flickers, camera zoom, or stray specks.

## Usage

```sh
# Print model recommendations and prompting rules
uv run tools/bot-avatar/build-bot-avatar.py --recommendations

# Recommended: Comic 2D Start==End videos -> < 1 MB floating 160px animated WebP pack (24f, < 16 MiB decoded RAM)
uv run tools/bot-avatar/build-bot-avatar.py \
  --from-videos ./raw-clips \
  --out ./bot.avatar.xdc \
  --name "My Bot" \
  --rev 1 \
  --presentation floating \
  --format webp \
  --matte flood \
  --size 160 \
  --flat-bg "#1B4332"

# Optional 3D/Pixar path: Apple Vision neural matting -> HEVC+Alpha .mov (+ optional VP9 .webm)
uv run tools/bot-avatar/build-bot-avatar.py \
  --from-videos ./raw-clips \
  --out ./bot.avatar.xdc \
  --name "My Bot" \
  --rev 1 \
  --presentation floating \
  --format video \
  --matte vision \
  --size 384 \
  --flat-bg "#1B4332"

# Pack pre-encoded HEVC+Alpha (.mov) and optional VP9+Alpha (.webm) clips
uv run tools/bot-avatar/build-bot-avatar.py \
  --from-preencoded ./encoded-clips \
  --out ./bot.avatar.xdc \
  --name "My Bot" \
  --rev 1 \
  --include-webm
```
