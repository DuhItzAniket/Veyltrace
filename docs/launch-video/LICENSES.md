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

## Sound effects

None are third-party. Every cue is synthesised by `make_sfx.py`. If a third-party sound is ever added, it must be CC0 (for example the Kenney packs on OpenGameArt) and listed here with its file name and licence page.

The film has no credits. CC0 needs none, and no CC-BY asset is used. If one ever is, its credit goes in the video description, never in the video.
