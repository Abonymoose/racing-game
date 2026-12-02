# GREYLINE

A minimal black & white pseudo-3D racer in pygame. Beat the bots, chase your own ghost, or
cruise an endless highway through the traffic.

## Run

```
pip install pygame numpy
python racing.py
```

## Controls

| Action | One player | Two players: P1 / P2 | Controller (Xbox names; PlayStation and Switch pads show their own) |
| --- | --- | --- | --- |
| Throttle | Up / W | W / Up | RT (analog) |
| Brake / reverse | Down / S | S / Down | LT (analog) |
| Steer | Left/Right, A/D | A D / Left Right | Left stick (analog) |
| Handbrake / drift | Space | Space / Right Ctrl | A |
| Reset car (race) / retry run (time trial) | R | R / Right Shift | Y |
| Change camera | C | C / . | X |
| Look back (hold) | Q | Q / / | LB |
| Pause | Esc / P | Esc / P | Menu |
| Screenshot | F12 | F12 | |

**Photo mode** (Pause → Photo Mode): Left/Right orbit the car, Up/Down raise or lower the
camera, Q/E (or LT/RT) zoom, H (or Y) hides the overlay, Enter/A or F12 saves a 2560 x 1440
photo to `screenshots/`.

Every driving key can be rebound in **Settings → Controls** (one tab each for one player,
player 1 and player 2); on-screen prompts follow your bindings. With two players, two
controllers means pad 1 drives P1 and pad 2 drives P2; with one controller it's player two's.

Menus: arrows or D-pad/left stick to move, Left/Right (or LB/RB) to change values,
Enter/A to confirm, Esc/B to go back. Controllers can be plugged in at any time, and
on-screen prompts switch to match whichever device you used last. Impacts, curbs, slides
and the start lights make the controller rumble.

## Menus

The title screen runs a live attract race behind the menu (now and then it's the highway
instead): **Play**, **Garage**,
**Achievements**, **Settings** and **Quit**. Your credits and career totals (races, podiums,
wins, titles) sit in the top right. On first launch you're offered a short **tutorial**
(throttle, brakes, drifting, slipstream, passing; +500 credits), which is also in Settings.
**Play** opens the mode select, six cards in two rows:

- **Quick race**: one race against 1-5 bots on any track and surface. Each race opens with a
  broadcast-style camera sweep (Enter/A skips it), then red-red-green: hold the revs in the
  band on the rev counter at green for a **perfect start** (over-rev and you'll spin the
  wheels). You start at the back of the grid.
- **2 Players**: split screen (top / bottom or side by side). Race a friend on any circuit
  with 0-5 bots, or set **Mode** to Free Roam and cruise the highway together (a crash puts
  you back on the road next to the other car, with your distance reset). Player two builds
  their car from your parts.
- **Free roam**: an endless highway with traffic. No laps, no timer: just you, the road and
  everyone else on it. Hit anything and the run is over; the distance you covered is your
  score (best run and total distance are kept, and every kilometre pays credits). Choose the
  **Road** (a three-lane-each-way **motorway** with a central barrier, a four-lane **one-way**,
  or a **two-way** road with oncoming traffic in the next lane), the **Traffic** (light,
  normal, heavy), the surface/time of day, **Day & weather** (off, slow, normal or fast: the
  day turns to sunset, night and dawn, and rain or snow can sweep in; the grip changes with
  the weather), and whether the **Radio** plays. The road runs
  through downtown, along the coast, through pine forest, farmland and the desert, with
  overhead signs counting down to the next region, bridges, street lights in the city and the
  sea on your right along the coast. Traffic keeps its distance, changes lanes to pass, and
  leans on the horn if you cut it up.
- **Championship**: a five-round season. Points go 25-18-15-12-10-8, the standings show
  between rounds, and the season ends on a podium. Pick a cup: World Tour (mixed surfaces),
  Asphalt Cup, Open Series, Night Series, Wet Season, or Wildcard (five random tracks). A season in progress is saved,
  so you can quit and carry on later.
- **Time trial**: solo standing-start runs against a ghost of your record run, with a live
  +/- delta. Records and ghosts are saved per track + surface in `records.json`.
- **Daily race**: the same random track, surface and grid for everyone, new every day.
  Your best finish of the day is kept.

## Racing HUD

Position and lap, timing, the live tower, the rev counter, a minimap, the gaps to the cars
directly ahead and behind, a live delta to your best lap (from lap two), a SLIPSTREAM marker,
and track records per track and surface. Time trials show sector splits against your ghost.
Settings → HUD → Clean leaves just position and speed. Crossing the line plays a chequered
finish card before the results.

## Free-roam HUD

Distance (km or miles), your best run and the run time, the rev counter, a lower-third card
when you enter a new region, milestones every 5 km, and a slow-motion moment if you crash.

## The bots

Bots race, not just lap: they attack slower cars (the inside of the next corner, or wherever
there's room, braking a touch later), cover the inside once when you're close behind, never
squeeze a car that's alongside, and back off rather than rear-end you. Everyone gets a
**slipstream**: tuck in behind a car on a straight for up to 7% more top speed (the HUD shows
SLIPSTREAM). Bots also make the occasional mistake (running wide, locking up, a slow exit),
more often on Easy and more often with you right behind them.

## Replays

Every race is recorded. Pick **Replay** on the results screen to watch it back with TV
trackside cameras that zoom to follow the car, plus chase, helicopter, bumper and orbit
cameras. Enter/A plays and pauses, Up/Down sets the speed (rewind, slow-mo, fast), Left/Right
picks which car to watch, R/Y changes camera, H hides the overlay.

## Achievements

23 achievements (first win, from the back, all surfaces, wins in the rain, championship,
grand slam, daily win, records, every circuit, a perfect start, collector, a 3-second slide,
gaining 5 places, slipstreaming, a two-player race, 10 km in one free-roam run, 100 km of
free roam...). They pop up as you earn them, and their IDs are ready to map onto Steam
achievements.

## Garage

Build your car from a body, an engine, tyres and a livery. Every part is a trade-off, and the
whole car must stay under the **1,330 kg** weight limit, so you can't have the best of
everything (the GT body can't take the V8, and the V12 only fits the four lightest bodies).

| Part | Options |
| --- | --- |
| Body | **Roadster** (open-top, lightest, sharpest handling), **Sprint** (short, light, agile), **Rally** (keeps its grip on gravel and snow), **Coupe** (all-rounder), **Proto** (a Le Mans prototype: the most grip), **Super** (mid-engined wedge, fast everywhere), **Muscle** (long hood, brutal in a straight line), **GT** (long, fast, planted, heavy) |
| Engine | **Rotary** (tiny, light, screams), **I4** (light), **Turbo I4** (lag, then boost, with a whistle and blow-off), **Flat 6** (low and growly), **V6** (balanced), **Electric** (instant torque, one gear, a rising whine), **V8**, **V10**, **V12** (more power, more weight). Each sounds different. |
| Tyres | **Soft** (most grip), **Medium**, **Hard** (less grip, more top speed), **Drift** (lets go early, slides keep their speed) |
| Livery | **Plain**, **Stripe**, **Twin** stripes, **Pinstripe**, **Side stripe**, **Sash**, **Hood** (blacked-out bonnet), **Two-tone**, **Hoops**, **Arrow**, **Flag** (chequered bonnet), **Roundel** (race number on the doors), **Checker** roof. Cosmetic. |

The stat bars (top speed, acceleration, grip, handling) and the weight bar preview any part
before you fit it. You start with the Coupe, V6 and medium tyres; the rest is bought with
credits. Races pay by finishing position, scaled by difficulty, grid size and distance
(championship rounds and the daily race pay more), a new time-trial record pays a bonus, and
the season podium pays a title bonus. Bots run random legal builds too. Open the Garage from
the title screen, from the **Car** row on any event setup, or between championship rounds.

## Settings

- **HUD** (full / clean), **Units** (km/h or mph), **Motion FX** (speed lines, camera shake
  and the wider view at speed), **Assist** (braking assist slows you for corners if you come in
  too fast), **Vibration**.
- **Music / SFX**: separate volumes for the menu music and for engines, tyres and effects.
- **Quality** (Low / Medium / High / Ultra) trades draw distance, scenery density, car
  detail, particles, vignette and bot engine sounds for frame rate.
- **FPS cap** limits the frame rate (30-240 or OFF). **VSync** (on by default) removes
  tearing and locks to your monitor's refresh rate; it applies after a restart, so turn it
  off to run above your refresh rate.
- **Window**: 1280x720 up to the largest 16:9 size that fits your desktop. You can also
  drag the window edges.
- **Resolution** (720p / 900p / 1080p / 1440p): how sharp the 3D world is drawn while you
  drive. Higher suits big screens but costs frame rate; the menus and HUD are scaled up.
- **Split screen**: top / bottom (wide views) or side by side (tall views) for two players.
- **Highway**: the free-roam road (motorway, one-way or two-way).
- **Controls**: rebind the driving keys. **Tutorial**: replay the first-launch lesson.

Settings are also in the pause menu (the race waits).

## Tracks, settings and surfaces

Every circuit has its own setting:

| Track | Setting |
| --- | --- |
| Classic | Farmland: fields with crop rows, fences, barns and silos, hay bales, wind turbines on the ridge |
| Speedway | Superspeedway: a concrete wall and catch fence all the way round the outside, huge grandstands, light towers, an infield with the pits and a scoring pylon |
| Hairpins | Mountain pass: rock outcrops on the inside of the hairpins, guard rails, pines, snow-capped peaks |
| Figure 8 | Airfield: a runway with its markings and edge lights, hangars, the control tower, parked planes, a windsock |
| Grand Prix | Grand prix park: grandstands at the corners, the pit building, sponsor boards, marshal posts, a ferris wheel |
| Coastline | Seafront: the sea and its beach along the main straight, palms, umbrellas, lifeguard towers, beach huts, a pier, a lighthouse with a sweeping beam at night, sailing boats, villas, the sun setting over the water |
| City Loop | Downtown: concrete walls you can hit, street lamps, office towers and apartment blocks with lit windows after dark, a footbridge over the straight, a skyline all round |
| Twister | Pine forest: dense woods, boulders, cabins, guard rails, alpine peaks |
| Ring | Motor stadium: grandstands, light towers, the pit building, a big screen |

**Random** generates a circuit for any seed (Enter on SEED picks a new one) and gives it a
farmland, forest, mountain or open-country setting.

Surfaces: Asphalt (dusk), Day (bright sun), Snow (low grip, snowfall), Dirt (loose, dust),
Rain (wet, less grip, spray and rain), Night (short sight distance, headlights, tail lights,
floodlights and lit windows).

Championship cups: World Tour, Asphalt Cup, Open Series, Night Series, Wet Season and
Wildcard. The daily race keeps a streak if you race it on consecutive days.

## Sound

All audio is synthesized live with numpy; there are no sound files. The engine is a small
model with two layers: a clear engine note built from crank-order harmonics (every engine
has its own firing order and pitch), and combustion pulses through exhaust pipe resonances
for texture. The turbo spools up with a whistle and lets off with a blow-off; the electric
motor is a clean whine instead.
There's a gearbox with shifts, a rev limiter, and exhaust pops when you lift off. Nearby bots
(and traffic) have their own panned engines, matching their builds, plus tyre squeal, road
rumble and wind. On the highway: horns (cars and trucks sound different), the whoosh of
passing close, and a crash that sounds like one. Three music loops (kick, hats, pluck bass,
pads, arpeggio) are rendered at startup; they play in the menus and on the free-roam radio.


## Font

The UI uses [Saira Condensed](https://fonts.google.com/specimen/Saira+Condensed), bundled in
`fonts/` under the SIL Open Font License (`fonts/OFL.txt`).

## Files

| File | Contents |
| --- | --- |
| `racing.py` | Entry point: race/trial rules, modes, championship, two players, tutorial, app flow, saves |
| `render.py` | 3D world: sky and horizons, track and highway layers, buildings, props, sea, car and traffic models, particles, hi-res photos |
| `scenery.py` | Per-track scenery: tyre walls / guard rails, floodlights, gantry, grandstand |
| `envs.py` | Each circuit's setting: buildings, walls, stands, props and ground shapes |
| `highway.py` | Free roam: the endless road, its regions and scenery, and the traffic |
| `cruise.py` | Free-roam sessions: runs, crashes, distance, the autopilot for the attract mode |
| `hud.py` | In-race HUD: position, timing tower, tachometer, minimap, banners |
| `ui.py` | UI toolkit (fonts, slanted buttons, input prompts) and all menu screens |
| `inputs.py` | Keyboard + controller input, rebindable keys, menu actions, rumble |
| `replay.py` | Race recording, playback and TV cameras |
| `achievements.py` | Achievement list and unlocking |
| `car.py` | Drift physics, slipstream, gearbox, bot racecraft, collisions |
| `garage.py` | Car parts, weight limit, stats, credits |
| `track.py` | Circuits and the random track generator |
| `audio.py` | Engine synthesis, streaming mixer, effects, music channel |
| `music.py` | Menu music loops, synthesized at startup |
| `config.py` | Tuning: speed, surface themes, cameras, difficulty |

Saves: `settings.json` (options), `records.json` (time-trial records and ghosts) and
`profile.json` (credits, parts and builds, career totals, achievements, the season in
progress, today's daily best, your free-roam best run and total distance). Key bindings are saved with the settings.
