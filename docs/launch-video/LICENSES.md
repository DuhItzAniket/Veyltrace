# Launch film: assets and licences

Every asset in the film is self-made or CC0 / public domain. Copies of each licence page are kept with the downloads, under `veyltrace-logs/video/audio/**/evidence/`; they are not in the repo. Nothing paid, nothing needing an account.

## Made for this film (Apache-2.0 with the repo)

| Asset | Made by |
|---|---|
| All 3D geometry: campus, lab blocks, the ten stations, the guide bot, laptop, logo | `blender/*.py` (procedural, no imported models or textures) |
| All materials and lighting | `blender/vt_lib.py` |
| Laptop screen texture | the console's own verdict view of the `synth-ai-record` fixture run (a synthetic case; the LLM reply in it is the project's scripted test provider), captured by `capture_verdict.mjs` from the console build with the run and case ids cropped off. `make_textures.py` draws the stand-in used before that capture |
| All sound cues (alert pings, fault sputter, whooshes, hops, arch chimes, gate, confirmation chord, logo) | `make_sfx.py` (synthesised from sines, filtered noise and envelopes; fixed seed) |
| The Veyltrace logo | the repo's `console/public/favicon.svg`, rebuilt in 3D |

## Third-party

| Asset | Source | Licence | Evidence |
|---|---|---|---|
| Inter typeface | bundled with Blender 5.3 (`datafiles/fonts/Inter.woff2`); also the console's UI font | SIL OFL 1.1 (use in rendered video is allowed) | Blender's bundled licence files |
| Blender 5.3 | blender.org | GPL (renders are the user's own; the GPL does not cover output) | blender.org/about/license |

## Music (chosen 5 Dec by Aniket)

| Track | Author (OpenGameArt user) | Length | Licence | Source | Use |
|---|---|---|---|---|---|
| **At Home – Orchestral** | wolfgang | 74.3 s | CC0 (page licence field, "CC0") | https://opengameart.org/content/at-home-orchestral (file: `cinematic-calm.wav`) | 0:18–1:14 of the source under the whole 56 s film; the swell lands on the verdict and the seal |

The licence page is saved with the download: `veyltrace-logs/video/audio/music/candidates/evidence/oga-at-home-orchestral.html`.

These candidates were auditioned and not used: "Once Upon a Time (loop)" (tad, CC0) and the Musopen recording of Grieg's "Morning Mood" (public domain).

### Round 2 (5 Dec): Aniket asked for different music; awaiting his pick

The picture and the sound cues stay as they are. Also auditioned on structure and not offered: "Magic Puzzle In-Game 1" (MintoDog, CC0), a steady loop with no build or ending; "The Hope" (TAD, CC0); and Holizna's other "Beginning" tracks. Each candidate is edited to the cut by `make_clip.py`'s `music_edit`:

- a start point and a tempo factor, so a lift in the track lands on CONFIRMED at 38.5 s;
- one crossfade into the track's own ending, so its final chord lands on the end card.

The licence pages are saved under `veyltrace-logs/video/audio/music/round2/evidence/`. Only CC0 and CC-BY are considered, never NC or ND, and none of these four is known to be registered with YouTube Content ID.

| Direction | Track | Author (OpenGameArt user) | Licence | Source | Edit |
|---|---|---|---|---|---|
| a, playful | Curious Critters (Extended Version) | Matthew Pablo | CC-BY 3.0 | https://opengameart.org/content/curious-critters | from 1:43.3 at ×1.005; into its outro at 40.8 s; last note at 53.7 s |
| b, warm minimal | The Budding of Consciousness | Yoiyami | CC0 | https://opengameart.org/content/the-budding-of-consciousness-%E2%80%93-cc0-ambient-minimalist-theme-yoiyami-blue-series-%E2%80%93-no4 | from 0:15.0; into its ending at 49.0 s (2 s crossfade) |
| c, cinematic | Fantasy Orchestral Theme | Joth | CC0 | https://opengameart.org/content/fantasy-orchestral-theme | its quiet passage from 0:35.9; into the build (1:57.0) at 27.6 s; into the end of its crescendo at 43.5 s; final chord at 51.4 s |
| d, light pulse | Beginning 6 (from the "Title Screens (Beginnings Collection)" pack) | Holizna (HoliznaCC0) | CC0 | https://opengameart.org/content/title-screens-beginnings-collection (file: `07 HoliznaCC0 - Beginning 6.ogg`) | from 0:08.5 at ×0.99; into its ending at 48.5 s; final chord at 51.7 s |

If the CC-BY track is chosen, its credit goes in the YouTube and LinkedIn descriptions, never on screen. The credit reads "Curious Critters" by Matthew Pablo (http://www.matthewpablo.com), CC-BY 3.0.

## Sound effects

None are third-party. Every cue is synthesised by `make_sfx.py`. If a third-party sound is ever added, it must be CC0 (for example the Kenney packs on OpenGameArt) and listed here with its file name and licence page.

The film has no credits. CC0 needs none, and no CC-BY asset is used. If one ever is, its credit goes in the video description, never in the video.
