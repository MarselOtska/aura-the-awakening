# AURA: The Awakening — design system

## Personality
A dormant machine waking up. Quiet, exact, a little lonely. The interface is a precision instrument from 2086, not a gamer HUD: thin rules, measured numbers, one living color. Restraint is the spectacle; when the signal-green finally blooms, it means something.

## Palette (tokens)
| token | hex | use |
|---|---|---|
| `--obsidian` | `#07080A` | void, page background |
| `--graphite-900` | `#0E1013` | panels |
| `--graphite-700` | `#1A1D22` | rules, inactive geometry |
| `--graphite-400` | `#4A4F57` | secondary text (AA on obsidian at 14px+: 4.6:1 measured against #07080A) |
| `--titanium` | `#C9CDD2` | primary text, metal highlights (13.4:1) |
| `--titanium-dim` | `#8A9097` | labels (6.4:1) |
| `--signal` | `#C8F135` | the one live color (electric lime): tracked points, active state, AURA's voice |
| `--signal-dim` | `#5E7A12` | signal at rest |
| `--moss-900` | `#10140A` | olive-black ground for the phone companion and AURA dialogue |
| `--moss-700` | `#26310F` | top of the phone gradient |
| `--alert` | `#FF5A36` | tracking lost, danger, used rarely |

Signal-green covers under 5% of any frame. No gradients except light falloff inside the 3D scene.

## Type
- Display: "Space Grotesk" is banned (overused). Use **"Inter Tight"** 500/600 at tight tracking (-0.02em) for chapter titles, set huge and left-aligned on a Swiss grid.
- Data and labels: **"JetBrains Mono"** 400, uppercase, +0.08em tracking, 11-12px. Every number is tabular.
- Scale: 12 / 14 / 18 / 28 / 48 / 96 / 160. Line length 60ch max for narrative text.

## Grid and spacing
12-column grid, 24px gutters, 8px base unit. HUD lives on the 4 corners and the bottom rule only; the center stays for the world. Hairline rules (1px titanium at 12% alpha) frame regions, like an engineering drawing. Corner ticks instead of boxes.

## 3D world
Abandoned research facility: brutalist concrete monoliths, brushed titanium panels, dust in volumetric shafts from a single overhead slit. PBR materials (roughness 0.35-0.8), one key light, cool fill, signal-green emissive accents only on things the player can affect. Fog to obsidian. Post: subtle bloom (signal only via luminance threshold), film grain 3%, vignette. No chromatic aberration spam.

## Holographic language
Holograms are scanline-banded, fresnel-edged, additive, with a 0.5 s "acquire" flicker when they first respond to the player. The facial point cloud is the hero visual: ~468 points rendered as tiny signal dots, depth-faded, mirroring the player in real time.

## Motion
- Easing: `expo.out` for arrivals, `power2.inOut` for camera moves, never bounce.
- Durations: UI 240 ms, panel reveals 600 ms, camera moves 2.4-4 s, chapter transitions 3.2 s.
- Camera is authored (Theatre.js sheet per chapter), never jittery; player input offsets the authored camera by at most 6 degrees.
- `prefers-reduced-motion`: camera cuts instead of moves, no grain, particles at 25%.

## Interaction feedback
Every recognized gesture answers within 1 frame visually and with a soft tick sound. Progress toward a held gesture is shown as a closing ring around the cursor (dwell 800 ms) so nothing needs fast or repeated movement. Tracking quality is always visible bottom-left: a 3-segment meter plus source label (HEAD / HAND / PHONE / KEYS).

## Accessibility
Every essential action has keyboard, mouse and touch equivalents. Assist mode widens hit targets 1.6x, slows timers 0.5x, enables auto-aim. Captions for all AURA lines. Focus rings visible (signal outline 2px). Minimum contrast AA.

## Phone companion (reference: Dribbble "Clony AI", principles only, no assets copied)
The phone is a hand-held controller, so it is friendlier and more tactile than the desktop HUD.
- Ground: vertical gradient `--moss-700` to `--obsidian`, with a faint lime network-line texture at 6% alpha.
- Accent fills are allowed here: lime pills with obsidian text for the primary action; on desktop lime stays under 5%.
- Shapes: 28px-radius pills and 24px-radius tiles with a 1px titanium border at 10% alpha and a subtle inner glass highlight. One hero tile (lime fill) per screen; the rest are dark glass.
- Onboarding: big centered two-line headline with the key word in lime ("Your body is the controller"), AURA's speech bubble, and a **slide-to-connect** track at the bottom (thumb with chevron, ">>>" hint). Keyboard and screen readers get a normal button with the same label.
- Home: header with status chips (connection quality, latency in ms); 2x2 tile grid (Camera, Motion, Touch pad, Disconnect) with an arrow glyph top-right of each; a floating bottom pill nav with one lime active circle.
- AURA speaks in chat bubbles: AURA lines in lime bubbles with dark text, system lines in dark bubbles; a three-dot typing indicator while AURA "thinks".
- AURA's avatar is our own: a soft lime energy orb with two dot eyes rendered from the same point-cloud language, not a robot.
- Type: Inter Tight 600 for headlines (32-40px), 500 for tiles; JetBrains Mono only for numbers (latency, fps).
