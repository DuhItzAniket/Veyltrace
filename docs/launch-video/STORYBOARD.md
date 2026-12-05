# Veyltrace v1.1.0 launch film: concept and storyboard

Issue #685 (Phase 5). The film is built entirely from Blender Python scripts in [`blender/`](blender/), and every asset is self-made or CC0. Renders and audio live outside the repo, in a work folder named by `VT_WORK` (see [Rebuild](#rebuild)).

**Brief (4 Dec):**
- CGI with Pixar-like warmth that introduces the product and must not feel like an ad;
- 40–60 s, for YouTube and LinkedIn;
- no people's names, and only things Veyltrace really has.

**Art direction (5 Dec):**
- a pure white page in the Veyltrace colours, which are the console's own light theme: white, brand green `#00ae42` / `#00873a` / `#e5f6eb`, neutral `#56605c`, and `--bad` `#c0262d` only for the fault;
- the guide bot stays;
- services are square lab / research-centre blocks, not houses;
- no phone;
- each lane (Observe, Reason, Explain) and each engine is named on screen.

## Two concepts

### A. "The Lantern and the Lab" (recommended)

A small hovering guide bot, with a lantern on its antenna, lives on a white research campus. A fault starts in one service. The guide catches the signal and carries it through the ten Veyltrace stations, in pipeline order:
- the stations of the **Observe** district wake one after another;
- **Reason** weaves the evidence and ranks the candidates;
- in **Explain**, the AI investigator *proposes*;
- back in **Reason**, the verifier's gate *decides*, with the same ten trials for every candidate;
- **Explain** stamps a receipt, and a replay lands on exactly the same seal.

Then the camera pulls back: it all ran on a PC, in the desktop app (the prop is a laptop). The film ends on the logo.

- **Why:** a character gives the film the Pixar-like heart the brief asks for. It is a story, not a fly-through or a feature list. The guide's eyes carry surprise, curiosity, doubt (at the AI's proposal) and satisfaction (at the verdict), with no dialogue.
- **Risk:** it is more animation work. I keep it small: one character, simple expressive parts (eyes, tilt, bob), no limbs to rig.

### B. "One Packet"

A single green packet travels the same route in one continuous camera move, like a tabletop marble machine. There is no character. It is minimal and product-design-like.

- **Why:** it is very clean and easy to keep on-brand.
- **Against:** it reads as a fly-through. It has no emotional beat, and the key idea ("AI proposes, the verifier decides") is harder to show without someone reacting to it.

**Recommendation: A.**

## Story rules (what is on screen is real)

| On screen | Real Veyltrace behaviour it shows | Source |
|---|---|---|
| Ten stations in order, three districts | the ten engines and their lanes | `AGENTS.md` §1–2, README "How it works" |
| The entry service's beacon turns amber | the alert watcher fires when an entry service breaks its latency or error SLO | README "Your own system (live)" |
| Crates into the dock, towers, radar, clock + change flag, bridges | ingest; signals; anomalies and onsets; time alignment and changes (deploy/config/flag) as evidence; dependency graph | README, `docs/02` |
| Loom threads become cloth | FaultLoom's evidence atoms | `docs/engines/06` |
| Podium ranks the candidates | Causatrix's rankers and slate | `docs/engines/07` |
| Dashed grey rings over two candidates | Relentra *proposes*; dashed like the console's AI badge, never green | README "Propose → verify" |
| Every candidate walks the same ten arches; green pass, red fail, grey untestable | Causentra runs ten fixed trials on every candidate, so the AI cannot argue for a favourite | `docs/engines/09` §1, README |
| Gate shows **CONFIRMED** | one of the four real labels (`CONFIRMED`, `LIKELY`, `INCONCLUSIVE`, `NO_FAULT`) | `docs/engines/09` |
| Seal stamped, replay lands on the same seal | in-toto receipt; `veyltrace replay` must reproduce the hash | README "Replayable" |
| Pull-back to a laptop prop running the desktop app | "Runs on a 16 GB PC"; desktop app | README "Local", "Use it" |

Kept out of the film:
- **Healing:** Veyltrace diagnoses, it does not fix, so the fault is never shown healing.
- **Numbers and accuracy claims.**
- **The phone.**
- **People's names or credits.**

## On-screen text (all of it)

- Station plaques: the engine name with its lane underneath, for all ten (Infralume/Observe … Causivra/Explain).
- District letters: **Observe**, **Reason**, **Explain** (the lanes' real names).
- The verdict word **CONFIRMED** on the gate.
- The laptop screen: the real console verdict card. The final render uses the polished Phase 3 screenshot.
- End card: the logo, the wordmark **Veyltrace**, and one line. Recommended line: **"Root-cause analysis you can check."** (the README says Veyltrace "aims to be the open engine, running on your own PC, whose answers you can check"). Alternatives: "AI proposes. A verifier decides." or no line at all.

The font is Inter (OFL-1.1, bundled with Blender), which is also the console's UI font.

## Shot list (24 fps, 56 s)

| # | Time | Frames | Shot | Camera | Sound |
|---|---|---|---|---|---|
| 1 | 0:00–0:05 | 120 | **The campus at rest.** White page; lab blocks with green panels; green packets flow through white pipes. The guide dozes on its perch. | slow crane down from wide to the guide | soft room tone; tiny packet ticks; music starts (sparse) |
| 2 | 0:05–0:09 | 96 | **The fault.** The checkout block's panels flicker and turn red. Red rides the pipe checkout → frontend, and the frontend beacon blinks amber (the alert). The guide's eyes snap open. | locked, slight drift; cut to a close-up of the eyes | electrical sputter; 3 soft alert pings; music pauses for one beat |
| 3 | 0:09–0:13 | 96 | **The campus revealed.** The guide shoots up with the red pulse in its lantern. Below: Observe, Reason and Explain, ten stations on one green route. | follow up, then a high wide | whoosh; music swells |
| 4 | 0:13–0:21 | 192 | **Observe**, five quick beats (about 1.6 s each), each framed with its plaque: Infralume takes crates in; Signalyth's rings light; Anomara's dish pings the broken signal; Causync's hands align and a change flag pops up; Causalith's bridges light the path. | match-cuts on the guide passing through | a clunk, rising ring chimes, a radar ping, clock ticks, bridge clicks, on the beat |
| 5 | 0:21–0:28 | 168 | **Reason**: FaultLoom weaves green evidence threads into cloth; the Causatrix podium ranks the top three candidates (mini blocks: checkout, frontend, recommend). | dolly along the loom, then up the podium | shuttle clacks; three podium thunks |
| 6 | 0:28–0:33 | 120 | **Explain**: Relentra's lens hovers over the slate; dashed rings appear over the two candidates it proposes (checkout, recommend); it passes frontend. The guide tilts its head (doubt). | slow push-in | soft glassy "hm" tone; a pencil-scratch tick per ring |
| 7 | 0:33–0:41 | 192 | **Reason**: Causentra. At the entrance, recommend's proposal is rejected (`claim_false`): its ring flashes red and breaks. All five candidates in the decision pool walk the same arches. Lamps go green / red / grey; arches whose trial does not apply stay dark. Four fail a mandatory trial and turn aside, checkout passes all four, the gate opens, and the seal and **CONFIRMED** turn green. The guide does two happy bounces. | low tracking shot beside the corridor, rising to the gate | a chime per arch (up = pass, low thud = fail); gate rumble; a bright resolving chord |
| 8 | 0:41–0:46 | 120 | **Explain**: Causivra. The card prints; the press stamps the green seal. Replay: a ghost seal descends and lands exactly on the same mark. | 3/4 close on the desk | printer whirr, stamp thunk, rewind whoosh, the *same* thunk again |
| 9 | 0:46–0:51 | 120 | **It ran here.** Pull back: the campus becomes the laptop screen with the desktop app's verdict card. The guide sits on the laptop's edge, content. | continuous pull-back | music resolves; a single soft key click |
| 10 | 0:51–0:56 | 120 | **End card.** The lantern's orb floats to the centre and becomes the bottom node of the V; the logo tile forms; the wordmark and one line appear. | locked | last chord; silence on the final half-second |

**4:5 cut.** The LinkedIn version (1080×1350) re-renders each shot rather than cropping the 16:9 master:
- the same camera is fitted on a per-shot share of the master's width (`FRAME_45` in `vt_shots.py`); the extra height is white page;
- the journey shots (4a–8) share one framing, so the guide's match cuts land on the same spot; shot 6 is framed wider, and the mark is scaled to match;
- the station plaques are built bigger in portrait (`PLAQUE_BOOST`), so they keep a cap height of 3 % or more;
- the end card stacks the logo above the wordmark;
- the district letters are bigger in portrait.

## Build notes (manager review, 5 Dec)

- **Lighting:**
  - a warm key, a cool fill and a bright rim (`studio_lights`); contact shadows come from the shadow-catcher floor.
  - Exposure is measured, not judged by eye: `exposure_check.py` on frames rendered with `VT_BGKEY=1`. Target: white clip < 1 % of object pixels, p99 luma ≤ 245; the lit green panels may clip one channel.
  - Round 2: the view exposure is −0.25 and the page's camera colour is raised by the same amount, so the page stays exactly #ffffff while white objects keep soft gradation (p95 luma fell from 215–233 to 190–216). The fill light is softer, for more form.
- **Vignette: none.** The brief asked for a pure white page, and a vignette would grey its edges.
- **Legibility:**
  - plaques turn to face the camera at the moment they are read (`face=`);
  - names have a cap height ≥ 3 % of frame height and hold ≥ 1 s;
  - the district letters are flat and matte, with no bevel;
  - checked at 1080×1350 too.
- **Motion:**
  - every camera and character key is Bezier-eased;
  - the guide squashes and stretches, anticipates and follows through, and its antenna lags the body;
  - emotions use the eye shapes and head tilts in `EMOTES` (sleep, surprise, curious, doubt, focus, happy);
  - packets ease out of and into each port (`ease_trip`).
- **Match cuts:** from 4a to 8 the guide sits on one screen mark (`MARK`, at the same size) on both sides of every cut. In between it drifts toward the action and reacts: a startled hop at the fault, eyes following Signalyth's rings, a jump at Anomara's ping, a curious then doubtful head tilt at Relentra's rings, two happy bounces at CONFIRMED, and a flinch at the stamp.
- **CONFIRMED (shot 7):** a 4.7 m plate with glowing letters (slight bloom); the camera settles on the gate at the decision and holds for over 2 s with a slow push.
- **Laptop (shot 9):** the pull-back ends with the screen at about 45 % of the frame, and the placeholder's headline is drawn large.
- **The campus never shows a verdict early:** its gate is blank until shot 7.
- **One case, end to end (manager decision, 5 Dec):** the film follows the console's `synth-ai-record` fixture (CONFIRMED, root cause checkout, AI on). The fault starts at checkout. The podium shows its top three. Relentra proposes checkout (admitted) and recommend (rejected, `claim_false`, at Causentra's entrance). Each arch shows that fixture's trial result for each candidate. The laptop in shot 9 shows the real verdict view of the same case, with its run and case ids cropped out.
- **Motion blur:** only on the fast shot 3.
- **Sound:**
  - cues are synthesised by `make_sfx.py` and placed frame-exact from each shot's cue list (`render.py --cues`);
  - `make_clip.py` edits the music to the cut, mixes it with the cues to −14 LUFS / −1.5 dBTP, measured on the encoded AAC (the encode adds overshoot), and muxes H.264.
- **Script names:** `sh01`…`sh10` follow the shot numbers above. `sh04a`–`e` are the five Observe beats.

## Style frames

Rendered in Cycles (OptiX) at 1920×1080, 128 samples, denoised. Files are in `$VT_WORK/style-frames/`:

- `s01_f0001.png`, `s01_f0115.png`: the campus at rest; the guide dozing.
- `s02_f0070.png`: the fault rides the pipes, and the beacon turns amber.
- `s03_f0001.png`: the campus overview with the three districts and ten plaques.
- `s05_f0001.png`, `s04_f0001.png`: Observe beats (Infralume; Signalyth + Anomara).
- `s06_f0001.png`: Reason (FaultLoom, Causatrix).
- `s07_f0001.png`: Explain (Relentra proposes, with dashed rings).
- `s08_f0080.png`: Reason (Causentra's trials and the CONFIRMED gate).
- `s09_f0001.png`: Explain (Causivra's seal and the replay ghost).
- `s10_f0001.png`: the laptop with the desktop app's verdict.
- `s11_f0001.png`: the end card.

## Music and sound

See [LICENSES.md](LICENSES.md) for every asset, its source and its licence evidence.

**Music: "Fantasy Orchestral Theme"** (Joth, OpenGameArt, CC0). Chosen by a team vote on 5 Dec from four directions (playful, warm minimal, cinematic, light pulse), after the first pick, "At Home – Orchestral", was felt not to match the film. The others are listed in [LICENSES.md](LICENSES.md).
- `make_clip.py`'s `music_edit` cuts the track to the film in three parts, joined by 1.2 s equal-power crossfades:
  - 0:00–0:27.6 plays its quiet passage from 0:35.9, under the fault, the reveal and Observe;
  - 0:27.6–0:43.5 plays its build from 1:57.0, so the lift lands on CONFIRMED (0:38.5);
  - from 0:43.5 it plays the end of its crescendo from 2:28.4, so the final chord (0:51.4) sits under the end card.
- Music gain −16.8 dB against the cues at −4 dB, before the loudness pass.

**Sound effects:** all are synthesised by `make_sfx.py` (self-made): alert pings, the fault sputter, whooshes, hops and landings, rising ring chimes, the shuttle clack, Relentra's "hm", arch chimes, the gate, the confirmation chord, the logo pop and shimmer. No third-party sounds are used.

**Mix:** ffmpeg, −14 LUFS integrated, −1.5 dBTP, both measured on the encoded file.

## Render budget (measured)

Measured on the RTX 4050 Laptop GPU with OptiX, 1920×1080, 128 samples, denoised: **8–20 s per frame** (style frames; median about 13 s).
- With motion blur, about 17 s per frame.
- The 56 s master is 1,344 frames: **about 6–7 h at 1080p**.
- 4K is about 4× the pixels, so about 25 h. That is too long on a GPU shared with the Phase 3 builds.
- **Plan:** a 1080p master. The 4:5 LinkedIn cut is about 1,344 more frames at 1080×1350, about 5 h.
- Both render in the background, in resumable chunks: frames already on disk are skipped.

## Rebuild

Everything outside git (downloads, cues, frames, the mixed films) lives in one work folder, named by `VT_WORK`. [`build_film.sh`](build_film.sh) runs the whole chain:

```bash
VT_WORK=<work folder> BLENDER=<blender executable> VT_FONT=<Inter.woff2> bash build_film.sh [sfx|screen|frames|mix]
```

1. **sfx:** `make_sfx.py` synthesises the sound cues into `$VT_WORK/audio/sfx/synth`.
2. **screen:** `make_textures.py` draws the stand-in screen. With `PLAYWRIGHT_CORE` and `CONSOLE_DIR` set, `capture_verdict.mjs` captures the console's real verdict view, which shot 9 then uses.
3. **frames:** for each shot, `render.py --cues` writes the cue list and `render.py --frames` renders both cuts in 24-frame chunks. Chunks already on disk are skipped, so the step resumes.
4. **mix:** `make_clip.py` assembles the four files from the specs in [`cuts/`](cuts/): the 16:9 master, the 4:5 cut, and a share copy of each under 9 MB.

The music is not downloaded by the script. Put the track from [LICENSES.md](LICENSES.md) at `$VT_WORK/audio/music/round2/src/FantasyOrchestralTheme_1.mp3` first.

| Variable | Used by | What it is |
|---|---|---|
| `VT_WORK` | all | the work folder, outside the repo |
| `BLENDER` | `build_film.sh` | the Blender 5.3 executable |
| `VT_FONT` | `make_textures.py` | the Inter typeface, e.g. Blender's `<version>/datafiles/fonts/Inter.woff2` |
| `VT_TEX`, `VT_FRAMES` | `blender/vt_shots.py` (shot 9) | optional; default `$VT_WORK/textures` and `$VT_WORK/style-frames` |
| `PLAYWRIGHT_CORE` | `capture_verdict.mjs` | a folder with `playwright-core` installed |
| `CHROME_EXE` | `capture_verdict.mjs` | optional; a Chromium executable, else Playwright's own (`npx playwright-core install chromium`) |
| `CONSOLE_DIR` | `build_film.sh` (screen) | a checkout's `console/` after `pnpm install` and `pnpm build` |

Tools the released cut was built with:

- Blender 5.3 (Cycles with OptiX on an RTX 4050 Laptop GPU);
- Python 3.11 with numpy 1.26 and Pillow 12, run outside the uv workspace;
- ffmpeg 9.0 (libx264, AAC, `loudnorm`, `alimiter`, `atempo`, `ebur128`);
- Node 25 with playwright-core 1.55 and its Chromium; pnpm 12 for the console build;
- bash.

The mix is reproducible: rebuilt from `cuts/` and the same frames, the audio is bit-identical. The video differs from the released files only by encoder noise (x264's threaded rate control; 47.5 dB PSNR for the share copy).
