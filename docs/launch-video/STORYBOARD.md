# Veyltrace v1.1.0 launch film: concept and storyboard

Issue #685 (Phase 5). The film is built entirely from Blender Python scripts in [`blender/`](blender/), and every asset is self-made or CC0. Renders and audio live outside the repo, in `veyltrace-logs/video/`.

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

Then the camera pulls back: it all ran on a laptop, in the desktop app. The film ends on the logo.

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
| Pull-back to a laptop running the desktop app | runs locally on a 16 GB laptop; desktop app | README "Local", "Use it" |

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
- End card: the logo, the wordmark **Veyltrace**, and one line. Recommended line: **"Root-cause analysis you can check."** (the README says Veyltrace is "the open, laptop-runnable engine whose answers you can check"). Alternatives: "AI proposes. A verifier decides." or no line at all.

The font is Inter (OFL-1.1, bundled with Blender), which is also the console's UI font.

## Shot list (24 fps, 56 s)

| # | Time | Frames | Shot | Camera | Sound |
|---|---|---|---|---|---|
| 1 | 0:00–0:05 | 120 | **The campus at rest.** White page; lab blocks with green panels; green packets flow through white pipes. The guide dozes on its perch. | slow crane down from wide to the guide | soft room tone; tiny packet ticks; music starts (sparse) |
| 2 | 0:05–0:09 | 96 | **The fault.** The payment block's panels flicker and turn red. Red rides the pipes payment → checkout → frontend, and the frontend beacon blinks amber (the alert). The guide's eyes snap open. | locked, slight drift; cut to a close-up of the eyes | electrical sputter; 3 soft alert pings; music pauses for one beat |
| 3 | 0:09–0:13 | 96 | **The campus revealed.** The guide shoots up with the red pulse in its lantern. Below: Observe, Reason and Explain, ten stations on one green route. | follow up, then a high wide | whoosh; music swells |
| 4 | 0:13–0:21 | 192 | **Observe**, five quick beats (about 1.6 s each), each framed with its plaque: Infralume takes crates in; Signalyth's rings light; Anomara's dish pings the broken signal; Causync's hands align and a change flag pops up; Causalith's bridges light the path. | match-cuts on the guide passing through | a clunk, rising ring chimes, a radar ping, clock ticks, bridge clicks, on the beat |
| 5 | 0:21–0:28 | 168 | **Reason**: FaultLoom weaves green evidence threads into cloth; the Causatrix podium ranks three candidates (mini blocks). | dolly along the loom, then up the podium | shuttle clacks; three podium thunks |
| 6 | 0:28–0:33 | 120 | **Explain**: Relentra's lens hovers over the slate; dashed rings appear over two candidates. The guide tilts its head (doubt). | slow push-in | soft glassy "hm" tone; a pencil-scratch tick per ring |
| 7 | 0:33–0:41 | 192 | **Reason**: Causentra. All three candidates walk the same ten arches, proposed or not. Lamps go green / red / grey. Checkout stops at red, frontend stops at red, payment passes, the gate opens, the seal and **CONFIRMED** turn green. The guide does a happy bob. | low tracking shot beside the corridor, rising to the gate | a chime per arch (up = pass, low thud = fail); gate rumble; a bright resolving chord |
| 8 | 0:41–0:46 | 120 | **Explain**: Causivra. The card prints; the press stamps the green seal. Replay: a ghost seal descends and lands exactly on the same mark. | 3/4 close on the desk | printer whirr, stamp thunk, rewind whoosh, the *same* thunk again |
| 9 | 0:46–0:51 | 120 | **It ran here.** Pull back: the campus becomes the laptop screen with the desktop app's verdict card. The guide sits on the laptop's edge, content. | continuous pull-back | music resolves; a single soft key click |
| 10 | 0:51–0:56 | 120 | **End card.** The lantern's orb floats to the centre and becomes the bottom node of the V; the logo tile forms; the wordmark and one line appear. | locked | last chord; silence on the final half-second |

**4:5 cut.** The LinkedIn version (1080×1350) re-renders each shot rather than cropping the 16:9 master:
- the same camera is fitted on a per-shot share of the master's width (`FRAME_45` in `vt_shots.py`); the extra height is white page;
- the end card stacks the logo above the wordmark;
- the district letters are bigger in portrait.

## Build notes (manager review, 5 Dec)

- **Lighting:**
  - a warm key, a cool fill and a bright rim (`studio_lights`); contact shadows come from the shadow-catcher floor.
  - Exposure is measured, not judged by eye: `exposure_check.py` on frames rendered with `VT_BGKEY=1`. Target: white clip < 1 % of object pixels, p99 luma ≤ 245; the lit green panels may clip one channel.
- **Vignette: none.** Aniket asked for a pure white page, and a vignette would grey its edges.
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
- **Motion blur:** only on the fast shot 3.
- **Sound:**
  - cues are synthesised by `make_sfx.py` and placed frame-exact from each shot's cue list (`render.py --cues`);
  - `make_clip.py` mixes the music and cues to −14 LUFS / −1 dBTP and muxes H.264.
- **Script names:** `sh01`…`sh10` follow the shot numbers above. `sh04a`–`e` are the five Observe beats.

## Style frames

Rendered in Cycles (OptiX) at 1920×1080, 128 samples, denoised. Files are in `veyltrace-logs/video/style-frames/`:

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

**Music (CC0), recommended: "At Home – Orchestral"** (OpenGameArt, 74 s).
- Calm and warm through most of the track, then it swells near the end (short-term loudness rises from about −25 to −21 LUFS from 0:56). Measured with ffmpeg; nobody has listened to it yet.
- Edit plan: start at 0:18 in the source, so the swell lands on the verdict and the seal (0:38–0:46 in the film). The last chord then sits under the end card.
- **Alternative: "Once Upon a Time (loop)"** (CC0, 57.7 s, storybook orchestral). Almost exactly our length, but it is a loop with flat dynamics (LRA 1.7 LU), so it does not build.
- **Third: Grieg's "Morning Mood"** (public-domain Musopen recording). It builds best but is very familiar, so it risks sounding like an ad.
- All three are in `veyltrace-logs/video/audio/music/candidates/` for a human to audition before the mix.

**Sound effects:**
- CC0 packs by Kenney (from OpenGameArt): Interface Sounds, UI Audio and Sci-fi Sounds, plus single CC0 OpenGameArt sounds (sonar ping, clock tick, swishes).
- Tonal cues (the arch chimes, the confirmation chord, the alert pings) are synthesised by `make_sfx.py`, so they are self-made and in key with the music.

**Mix:** ffmpeg, −14 LUFS integrated, −1 dBTP.

## Render budget (measured)

Measured on the RTX 4050 Laptop GPU with OptiX, 1920×1080, 128 samples, denoised: **8–20 s per frame** (style frames; median about 13 s).
- With motion blur, about 17 s per frame.
- The 56 s master is 1,344 frames: **about 6–7 h at 1080p**.
- 4K is about 4× the pixels, so about 25 h. That is too long on a GPU shared with the Phase 3 builds.
- **Plan:** a 1080p master. The 4:5 LinkedIn cut is about 1,344 more frames at 1080×1350, about 5 h.
- Both render in the background, in resumable chunks: frames already on disk are skipped.
