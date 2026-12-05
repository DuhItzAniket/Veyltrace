# Launch film: assets and licences

Every asset in the film is self-made or CC0 / public domain. Copies of each licence page are kept with the downloads, under `$VT_WORK/audio/**/evidence/` (the film's work folder, see STORYBOARD.md, Rebuild); they are not in the repo. Nothing paid, nothing needing an account.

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

## Music (the one track in the film)

| Track | Author (OpenGameArt user) | Licence | Source | Use |
|---|---|---|---|---|
| **Fantasy Orchestral Theme** | Joth | CC0 (page licence field, "CC0") | https://opengameart.org/content/fantasy-orchestral-theme (file: `FantasyOrchestralTheme_1.mp3`) | edited to the cut by `make_clip.py`'s `music_edit`: its quiet passage from 0:35.9 at film 0:00; the build from 1:57.0 at film 0:27.6, so the lift lands on CONFIRMED (0:38.5); the end of its crescendo from 2:28.4 at film 0:43.5, so the final chord (0:51.4) sits under the end card; 1.2 s equal-power crossfades |

It was chosen by a team vote on 5 Dec. The licence page is saved with the download: `$VT_WORK/audio/music/round2/evidence/oga-fantasy-orchestral-theme.html`. CC0 needs no credit. An optional courtesy line for a video description: Music: "Fantasy Orchestral Theme" by Joth (OpenGameArt), CC0.

### Auditioned, not in the film

None of these ships; they are listed so the choice can be traced. Only CC0 and CC-BY tracks were considered, never NC or ND, and none is known to be registered with YouTube Content ID.

| Track | Author (OpenGameArt user) | Licence | Source | Why not |
|---|---|---|---|---|
| At Home – Orchestral | wolfgang | CC0 | https://opengameart.org/content/at-home-orchestral | the first pick; on hearing the cut it did not match the film |
| Curious Critters (Extended Version) | Matthew Pablo | CC-BY 3.0 | https://opengameart.org/content/curious-critters | vote option a (playful) |
| The Budding of Consciousness | Yoiyami | CC0 | https://opengameart.org/content/the-budding-of-consciousness-%E2%80%93-cc0-ambient-minimalist-theme-yoiyami-blue-series-%E2%80%93-no4 | vote option b (warm minimal) |
| Beginning 6 ("Title Screens (Beginnings Collection)") | Holizna (HoliznaCC0) | CC0 | https://opengameart.org/content/title-screens-beginnings-collection | vote option d (light pulse) |
| Once Upon a Time (loop) | tad | CC0 | OpenGameArt | first round |
| "Morning Mood" (Grieg), Musopen recording | Musopen | public domain | musopen.org | first round |
| Magic Puzzle In-Game 1; The Hope; Holizna's other "Beginning" tracks | MintoDog; TAD; Holizna | CC0 | OpenGameArt | a steady loop with no build or ending, or no lift where the film needs one |

## Sound effects

None are third-party. Every cue is synthesised by `make_sfx.py`. If a third-party sound is ever added, it must be CC0 (for example the Kenney packs on OpenGameArt) and listed here with its file name and licence page.

The film has no credits. CC0 needs none, and no CC-BY asset is used. If one ever is, its credit goes in the video description, never in the video.
