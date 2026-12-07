# tomo-reveal

Introduce a tomogram and its segmentations as a movie, with UCSF ChimeraX:

1. **slice** through the tomogram, one plane at a time, with nothing else shown;
2. **fade in** each segmentation in turn, after the slicing or while the slice
   moves back, with a legend entry in its colour;
3. **spin** (or rock) the finished scene;
4. write the result as a **movie file**.

It works on whatever is open. The tomogram is the volume that holds
continuous density; every other displayed model is a layer to reveal: a binary
mask volume, one class of a label volume, a surface, a marker set, an atomic
model. Names, colours, opacities and the camera view are taken from the
session, so the movie ends on the scene as you arranged it.

## Requirements

- UCSF ChimeraX. Developed and tested with 1.12 only; storyboard files in
  TOML need a ChimeraX built on Python 3.11 or later. ChimeraX carries its own
  ffmpeg, so nothing else is needed to encode.
- Python 3.9+ for the command line. Recording needs only the standard
  library; `split-labels` and `phantom` need `numpy` and `mrcfile`.

```
pip install -e .            # the tomo-reveal command
pip install -e .[volumes]   # plus split-labels and phantom
```

### ChimeraX 1.12 without administrator rights

A session saved by ChimeraX 1.12 does not open in older releases. If your
system only offers an older one, `tools/install_chimerax.sh` installs 1.12 for
you alone, into one directory, without root and without using the home
directory for settings or cache:

```
cd /some/directory/with/6GB/free
/path/to/tomo-reveal/tools/install_chimerax.sh --accept-license
./chimerax-1.12/bin/chimerax
```

- ChimeraX 1.12 is published as `.deb` (Ubuntu 22.04, 24.04), `.rpm` (RHEL,
  Rocky, Alma 9 and 10) and flatpak only: there is no generic Linux archive and
  no RHEL 8 build. On Ubuntu 22.04/24.04 and RHEL-like 9/10 the script unpacks
  the package into the directory. On any other Linux, RHEL 8 included, it
  builds an Apptainer image (Ubuntu 22.04 with ChimeraX inside) in the
  directory; that needs `apptainer` or `singularity` and access to Docker Hub.
- `--accept-license` states that you have read and accept the UCSF ChimeraX
  Non-Commercial Software License (non-commercial use only); the script then
  submits the download form for you. Without it the script prints the licence
  address and stops. Or download the package in a browser and pass
  `--package FILE`; for the container that is the Ubuntu 22.04 `.deb`.
- Settings, cache and bundles go to `chimerax-1.12/userdata`
  (`CHIMERAX_USERDIR` moves them). ChimeraX itself still caches files fetched
  from databases in `~/Downloads/ChimeraX`.
- In the container, the home directory, the current directory and the
  machine's data file systems are visible; `CHIMERAX_BIND=/a,/b` adds more. If
  the window fails with `Could not initialize GLX`, set `CHIMERAX_NV=0` or
  `CHIMERAX_NV=1` in front of the command (whether to use the NVIDIA driver).
- The image must be built on a local disk: network file systems (GPFS, NFS,
  Lustre) refuse the file attributes the build sets, and it fails with
  `lsetxattr: invalid argument`. When the install directory is on one, the
  script builds in a local directory it finds (`/scratch/<you>`, `/scratch`,
  `/tmp`, ...); `--build-dir DIR` names one yourself. `--help` lists the rest.

Tested on Ubuntu 22.04 from the Ubuntu 22.04 package: the unpack, and the
container build and a windowed run on an Intel-driven display. Not tested: the
automatic download, an `.rpm` unpack, RHEL 8, an NVIDIA-driven display in the
container, remote desktops.

## Quick start: a movie from your own session

Nothing to install beyond ChimeraX. Get the code, open your session, and type
three commands on the ChimeraX command line.

```
git clone https://github.com/kyledent/tomo-reveal.git
```

(or *Code > Download ZIP* on the repository page, and unpack it). Then, in
ChimeraX, with the session that holds the tomogram and its segmentations open:

```
open /path/to/tomo-reveal/chimerax/tomoreveal_cmd.py
tomoreveal ~/reveal.mp4 preset hd dryRun true
tomoreveal ~/reveal.mp4 preset hd
```

The first line adds the `tomoreveal` command for this ChimeraX run. The second
records nothing: it prints the planned sequence in the Log, so you can check
which volume was taken as the tomogram and which models as the layers. The
third records `~/reveal.mp4` at 1920 x 1080; leave the ChimeraX window open
and unobscured until the Log says the movie was written.

If the wrong volume was taken as the tomogram, name it: `tomogram #5`. This is
needed when the segmentations are stored as volumes of the same size as the
tomogram.

### Recipe: layers fade in as the slice retreats, then the scene tilts

```
tomoreveal ~/reveal.mp4 tomogram #5 preset hd revealWhen retreat introView top finalView low sweepSeconds 3.3 retreatSeconds 6 fadeSeconds 3.5 flySeconds 1.8 leadInSeconds 0.3 outro none endHoldSeconds 1.5
```

Face-on to the slices, the slice runs through the volume (2 s), then moves
back to its resting plane over 6 s while the segmentations fade in, each over
3.5 s and overlapping the next; the camera then tilts to the `low` view over
1.8 s and holds for 1.5 s. About 11.5 s in all.

| To change | Edit |
|---|---|
| The final camera | `finalView`: `top`, `high`, `oblique`, `oblique-left`, `oblique-right`, `low`, `front`, `side`, or two angles such as `60,15` (see *Camera presets*) |
| How gradual the fade is | `fadeSeconds` (each layer) and `retreatSeconds` (the whole retreat) |
| How fast the tilt is | `flySeconds` |
| The forward pass | `sweepSeconds`: the forward pass takes the share of it that its distance is of the whole there-and-back |
| A spin at the end | `outro spin outroSeconds 8` |
| Size and quality | `preset draft` (640 x 360, quick look), `standard`, `hd`, `4k`; `quality highest` |
| A caption | `title "My tomogram"` |
| Names beside the layers | rename the models (`rename #3 Membranes`); a model still named after its file is not listed |
| A scale bar | `scalebar auto scalebarLabel "200 nm"` |

The frames are kept uncompressed in the system's temporary folder while
recording (about 2 GB for this recipe at `hd`); `framesDir /some/big/disk`
puts them elsewhere. `writeStoryboard ~/reveal.toml` writes the sequence as a
file you can edit step by step and play back with `storyboard ~/reveal.toml`.

## Three ways to use it

### 1. Inside ChimeraX, on the session you have open

```
open /path/to/tomo-reveal/chimerax/tomoreveal_cmd.py
tomoreveal ~/reveal.mp4 dryRun true        # print the storyboard, record nothing
tomoreveal ~/reveal.mp4 title "My tomogram" sweepSeconds 10
```

The movie is recorded at the size of the graphics window unless `size W,H` is
given (see *Headless or on screen* for sizes of another shape). To have the command in every ChimeraX, add the `open` line under
*Favorites > Settings > Startup*. `usage tomoreveal` lists every option.

### 2. From a saved session

```
tomo-reveal movie --session scene.cxs -o reveal.mp4
```

### 3. From files, with no session

```
tomo-reveal movie --tomogram tomo.mrc \
    --seg Membranes=membranes.mrc --seg Ribosomes=ribosomes.mrc,color=#56b4e9 \
    -o reveal.mp4 --title "My tomogram" --save-session scene.cxs

tomo-reveal movie --tomogram tomo.mrc --labels labels.mrc \
    --label-name 1=Membranes --label-name 2=Ribosomes -o reveal.mp4
```

`--seg` takes anything ChimeraX can open; mask volumes are shown as surfaces
at level 0.5 (`,level=` changes it; `--seg-step 2` halves the surface
resolution for large masks). `--save-session` keeps the scene so it can be
adjusted by hand and re-recorded by route 1 or 2.

To try it without data:

```
tomo-reveal phantom -o phantom/
tomo-reveal movie --tomogram phantom/tomogram.mrc --labels phantom/labels.mrc -o phantom.mp4
```

To check a movie at a glance, `tomo-reveal sheet reveal.mp4 -o sheet.png`
tiles evenly spaced frames into one image (needs `ffmpeg` on the PATH).

## The storyboard

`--dry-run` (or `dryRun true`) prints the plan without recording:

```
   0.00 s     12 frames  lead-in
   0.48 s    200 frames  sweep z 0 > 95 > 47
   8.48 s     50 frames  fly to final view
  10.48 s     63 frames  reveal Membranes (#2)
  13.00 s     63 frames  reveal Particles (#3)
  15.52 s     63 frames  reveal Filament (#4)
  18.04 s    200 frames  spin
  26.04 s     25 frames  end hold
  27.04 s    676 frames  total
```

Options can be given on the command line (`--sweep-seconds 10`), as ChimeraX
keywords (`sweepSeconds 10`), or in a storyboard file
(`--storyboard file.toml`; see [examples/storyboard.toml](examples/storyboard.toml)).
Later sources override earlier ones: defaults, then the file, then the command.

| Option | Default | Meaning |
|---|---|---|
| `fps`, `width`, `height`, `supersample` | 25, 1280, 720, 3 | Frame rate, frame size (even numbers) and edge smoothing. See *Quality and encoding*. |
| `axis` | `z` | The axis the slice moves along. |
| `sweep` | `through` | `through`: first plane, last plane, back to the rest plane. `bounce`: rest, last, first, rest. `once`: first to last. |
| `sweep_seconds` | 8 | Duration of the slicing. |
| `first_plane`, `last_plane` | displayed range | Limits of the slicing. |
| `rest_plane` | session's plane, else the middle | Where the slice stays while layers appear. |
| `intro_view` | `session` (`top` from files) | Camera while slicing: `session` or a preset (below). If it differs from `final_view`, the camera flies there over `fly_seconds` once the slicing ends. |
| `final_view` | `session` (`oblique` from files) | Camera for the reveal and the outro: `session` or a preset. |
| `reveal` | `fade` | `fade` or `pop`. |
| `reveal_when` | `after` | `after`: the layers appear one by one once the slicing is over. `retreat`: they fade in while the slice moves back to its resting plane. Each takes `fade_seconds`, and the starts are spread so that the last fade ends as the slice comes to rest; a fade longer than a layer's share of the retreat overlaps the next one. |
| `retreat_seconds` | the slice's own speed | How long the retreat takes. Lengthen it, with `fade_seconds`, for a more gradual fade: `--retreat-seconds 6 --fade-seconds 4`. |
| `fade_seconds`, `hold_seconds` | 1.5, 1 | Per layer. |
| `outro` | `spin` | `spin` (360° about the vertical), `rock` (`rock_degrees`), `none`. |
| `outro_seconds`, `end_hold_seconds`, `lead_in_seconds` | 8, 1, 0.5 | |
| `title`, `legend`, `label_size` | none, on, height / 30 | The caption and the per-layer legend; `label_size` is the text height in movie pixels. |
| `legend_filenames` | off | A layer still named after its file (`membranes.mrc`) gets no legend entry; turn this on to list those too. Rename the model, or give the layer a `name`, to have it listed under a proper name. |
| `scalebar`, `scalebar_label`, `scalebar_color` | `none`, the length, `white` | No scale bar by default: one that the session has is hidden for the recording and shown again afterwards. `auto` keeps the session's own bar; a number is a length in scene units. Either way the bar is put in the bottom right corner of the tomogram, with its length in bold above it. The label is the length in nm, Å or µm, or in `px` when the volume's voxel size is exactly 1 (not calibrated): give `scalebar_label "100 nm"` to say what it really is, or `none` for a bare bar. |
| `opaque_tomogram` | on | Draws the slice opaque, so a fading layer blends over it rather than hiding it. The slice keeps the greys the session shows: ChimeraX normally draws it translucent over the background, and the tool works out the resulting colours from the session's levels and puts the session's own settings back afterwards. |

### Quality and encoding

| Option | Default | Meaning |
|---|---|---|
| `preset` | none | `draft`, `standard`, `hd` or `4k`: size, smoothing, frame rate and quality in one word (table below). Anything given with it overrides that part. |
| `width`, `height` | 1280, 720 | Frame size in pixels. |
| `supersample` | 3 | Each frame is rendered this many times larger in each direction and averaged: smoother edges, slower rendering. 1 is off. |
| `fps` | 25 | Frames per second. Times in the storyboard are seconds, so changing it does not change the movie's length. |
| `quality` | `high` | `low`, `fair`, `medium`, `good`, `high`, `higher`, `highest`. Higher is a larger file. |
| `bitrate` | none | A target bit rate in kbit/s, used instead of `quality`. It is a target, not a cap. |
| `format` | from the suffix | `h264` (.mp4), `vp8` (.webm), `theora` (.ogv), `mov`, `avi`, `wmv`, `apng` (animated .png). A suffix that does not match the format is refused. |
| `round_trip` | off | Appends the frames in reverse, so the movie loops without a jump. |
| `frame_format` | `ppm` | How frames are kept on disk until encoding: `ppm` (fastest, largest), `png` (lossless, smaller), `jpeg` (smallest, lossy). |
| `frames_dir` | the temp directory | Where those frames are kept. |

| Preset | Size | Supersample | fps | Quality |
|---|---|---|---|---|
| `draft` | 640×360 | 1 | 15 | medium |
| `standard` | 1280×720 | 3 | 25 | high |
| `hd` | 1920×1080 | 3 | 30 | higher |
| `4k` | 3840×2160 | 2 | 30 | highest |

```
tomo-reveal movie --session scene.cxs -o check.mp4 --preset draft        # quick look
tomo-reveal movie --session scene.cxs -o talk.mp4 --preset hd --quality highest
tomo-reveal movie --session scene.cxs -o web.webm --preset standard --round-trip
```

`.mp4` (H.264, yuv420p) is the format that plays everywhere, including
presentation software. Rendering time grows with the number of pixels times
the square of `supersample`, so compose with `draft` and render once at the
final preset.

### A looping animation that fits a file size

A video does not play in a chat, an e-mail or every slide tool; an animated
PNG, GIF or WebP does, but is far bigger. `shrink` turns a recorded movie
into the best animation that stays within a size:

```
tomo-reveal shrink reveal.mp4 -o reveal.png --max-size 1MB       # animated PNG
tomo-reveal shrink reveal.mp4 -o reveal.gif --max-size 2MB -v    # GIF, listing each try
tomo-reveal shrink reveal.mp4 -o reveal.webp --max-size 750k
```

It lowers frame width and frame rate together, from `--max-width`/`--max-fps`
(640 px, 15 fps) towards `--min-width`/`--min-fps` (160 px, 5 fps), and keeps
the largest setting whose file fits; five or six trial encodings find it. The
movie's length and content are not changed, so a short movie comes out larger
and smoother than a long one: for a given limit, record less. If even the
smallest setting is too big the file is still written and the command exits
1. Plain margins left and right of the picture (columns that are background
in every frame) are cut off first, so a square volume in a 16:9 movie comes
out near square and larger; `--no-trim` keeps the full frame. Animated PNG and GIF use one palette of up to `--colors` (256) chosen from
the movie; WebP is lossy (`--quality`) and about half the size for the same
frames, but fewer programs show it. Needs ffmpeg.

### Editing the sequence

The options above are a short way of describing the usual sequence. For
anything else, write the sequence out as a file, edit it, and record from it:

```
tomo-reveal movie --session scene.cxs -o reveal.mp4 --dry-run --write-storyboard reveal.toml
# edit reveal.toml
tomo-reveal movie --session scene.cxs -o reveal.mp4 --storyboard reveal.toml
```

Inside ChimeraX: `tomoreveal ~/reveal.mp4 dryRun true writeStoryboard ~/reveal.toml`,
then `tomoreveal ~/reveal.mp4 storyboard ~/reveal.toml`.

The file holds the movie settings, the layers by name, and one `[[step]]`
table per step, in order. Steps can be reordered, repeated, deleted or added;
the file lists the step kinds and their entries in its own comments.

| `do` | Entries | |
|---|---|---|
| `hold` | `seconds` | Nothing changes. |
| `sweep` | `planes`, `seconds`, `axis`, `reveal`, `fade`, `legend` | The slice moves through the listed planes at constant speed. With `reveal = ["A", "B"]` those layers fade in meanwhile, with the starts spread so that the last fade ends with the sweep; `fade` is the seconds each takes (default: an equal share, so they follow one another; longer overlaps; 0 pops). |
| `view` | `view`, `seconds`, `fit` | Move the camera to `session`, a preset or `"TILT,TURN"`; `seconds = 0` cuts. `fit = "tomogram"` frames the volume alone, `"all"` (the default) everything. |
| `reveal` | `layer`, `fade`, `hold`, `opacity`, `legend` | Fade a layer in. |
| `hide` | `layer`, `fade`, `hold` | Fade a layer out. |
| `spin` | `degrees`, `seconds`, `axis` | |
| `rock` | `degrees`, `seconds`, `axis` | |
| `command` | `run`, `seconds` | Any ChimeraX command, or a list of them, then `seconds` of frames. |

All times are seconds. Every layer starts hidden. Any step may carry a `name`,
shown in the storyboard listing. For example, to slice through a second time
with the segmentations showing and then take one of them away:

```toml
[[step]]
do = "sweep"
name = "second sweep, layers on"
planes = [150, 299, 0, 150]
seconds = 10

[[step]]
do = "hide"
layer = "Membranes"
fade = 1.5
```

When a file has `[[step]]` tables they are the whole sequence, and the options
that describe the acts (`sweep`, `intro_view`, `outro` and so on) have no
effect. A mistake in a step is refused before anything is recorded, with the
step number and what is allowed there. See
[examples/sequence.toml](examples/sequence.toml).

### Camera presets

`intro_view` and `final_view` take `session` (keep the camera the session
has), one of the presets, or two angles `"TILT,TURN"` in degrees. Presets are
measured from looking straight down the sweep axis, face-on to the slices:
tilt leans the scene back, turn then swings it about the vertical. Each preset
is fitted to the frame automatically.

| Preset | Tilt, turn | |
|---|---|---|
| `top` | 0, 0 | Face-on to the slices. |
| `bottom` | 180, 0 | Face-on from behind. |
| `high` | 30, 20 | Slightly tilted. |
| `oblique` | 55, 20 | Three-quarter view. |
| `oblique-left` | 55, -20 | The same, swung the other way. |
| `oblique-right` | 55, 60 | Swung further round. |
| `low` | 75, 20 | Near edge-on. |
| `front` | 90, 0 | Edge-on. |
| `side` | 90, 90 | Edge-on from the side. |

```
tomo-reveal movie --session scene.cxs -o reveal.mp4 --intro-view top --final-view low
tomoreveal ~/reveal.mp4 introView top finalView 40,-35
```

#### A gallery of the views

To choose, render every view of your own scene into one captioned image:

```
tomo-reveal views --session scene.cxs -o views.png
tomo-reveal views --session scene.cxs -o views.png --view session --view oblique --view 40,-35
tomoviews ~/views.png views "top oblique 40,-35"          # inside ChimeraX
```

Each tile shows the scene as the movie ends (every layer displayed, the
tomogram on its resting plane), framed as the movie frames that view. Without
`--view` the gallery holds the session's own camera and all nine presets;
custom `TILT,TURN` views can be added to compare. `--width`/`--height` set the
tile size (640 x 360), `--columns` the grid, `--fit tomogram` frames the
volume alone, `--axis` and `--rest-plane` match a movie that slices another
way, and `--tiles-dir DIR` also keeps the single stills. The camera is put
back afterwards. No ffmpeg is needed.

A storyboard file can also say what is what, when the automatic choice is not
the one you want:

```toml
tomogram = "#1"

[[layer]]
models = "#3,4"        # several models fade in as one layer
name = "Ribosomes"
color = "#56b4e9"      # recolours the models; leave out to keep their colour
opacity = 0.8
```

## How the session is read

- **Tomogram**: the largest volume whose values are not a small set of
  integers. Name it (`tomogram #1`, `--tomogram-model '#1'`) if that is wrong.
- **Layers**: every other displayed top-level model, in model-number order.
  Hidden models are left out unless `includeHidden true` / `--include-hidden`.
- **Label volumes** (integer values, 3 to 64 of them) are split into one mask
  per value; the label volume itself is hidden. `tomo-reveal split-labels`
  does the same split to files.
- **Slicing range**: the tomogram's displayed region. If the session shows a
  single plane, the whole axis is swept and that plane is where the slice
  comes to rest.
- 2D labels and colour keys are never layers.

Afterwards the view is restored and the legend is removed; the tomogram is
left on its rest plane.

## The command script

The whole movie is a flat list of ordinary ChimeraX commands. `--emit-cxc
file.cxc` (or `cxc file.cxc`) writes it, so a movie can be inspected, edited
by hand and replayed in a ChimeraX that does not have this tool:

```
open scene.cxs
open reveal.cxc
```

A script refers to models by number, so it belongs to the session it was
written for. Layers made by splitting a label volume exist only after the
split; use `split-labels` first if the script is to stand alone.

## Headless or on screen

`tomo-reveal movie` runs ChimeraX headless (`--nogui --offscreen`) by default.
That works without a display, but ChimeraX then renders in software, which is
slow for large surfaces. `--gui` records in a ChimeraX window using the
graphics hardware.

The movie does not have to be the size or shape of the window. A desktop
window is left as it is; when its shape differs from the movie's, ChimeraX
keeps the horizontal field of view and crops or extends the frame vertically.
The legend and the `top` intro view are placed to allow for that. A view you
composed yourself is recorded with the same horizontal extent you see, so in
a movie wider than the window its top and bottom edges are cut: give the
window roughly the movie's shape, or leave `size` out to record the window
as it is.

### Recording without a display

On a machine reached over `ssh`, in a batch job, or anywhere else with no
desktop, ChimeraX cannot open a window (`could not connect to display`).
Start it with `--offscreen` and give the whole job in `--cmd`; it renders in
software, records, and exits. Nothing here needs a graphics card.

**A session you already have.** Open it, load the command, record, exit:

```
chimerax --offscreen --cmd "open scene.cxs; \
    open /path/to/tomo-reveal/chimerax/tomoreveal_cmd.py; \
    tomoreveal reveal.mp4 preset hd framesDir frames; \
    exit"
```

Every `tomoreveal` option works as it does in a window. The trailing `exit`
matters: without it ChimeraX stays running after the movie is written.

**Look at the plan before a long run.** `dryRun true` prints the sequence and
records nothing; it takes as long as opening the session:

```
chimerax --offscreen --cmd "open scene.cxs; \
    open /path/to/tomo-reveal/chimerax/tomoreveal_cmd.py; \
    tomoreveal reveal.mp4 preset hd dryRun true; exit"
```

**A fast draft first.** Software rendering is slow, and slowest while large
surfaces are on screen. `preset draft` (640 x 360) shows the timing and
framing in a fraction of the time of `preset hd`; change only that word for
the final run.

**Several models are volumes of the same size.** Name the tomogram by its
model number, as in a window: `tomoreveal reveal.mp4 tomogram #11 ...`
(`--tomogram-model '#11'` for the command line tool below).

**The same thing from the command line tool.** `tomo-reveal movie` starts
ChimeraX off screen itself, so with the package installed (`pip install -e .`)
these need no `--cmd`:

```
tomo-reveal movie --session scene.cxs -o reveal.mp4 --preset hd
tomo-reveal movie --tomogram tomo.mrc --seg Membranes=membranes.mrc -o reveal.mp4
tomo-reveal views --session scene.cxs -o views.png      # the camera gallery
```

**In a batch job.** The same command is the job's body. Give the frames a
directory with room (see *Disk space while recording*) and check the exit
status, which is not zero when a command fails:

```
#!/bin/bash
set -e
chimerax --offscreen --cmd "open scene.cxs; \
    open /path/to/tomo-reveal/chimerax/tomoreveal_cmd.py; \
    tomoreveal reveal.mp4 preset hd framesDir /local/scratch/frames; exit"
test -s reveal.mp4
```

**With a ChimeraX installed by `tools/install_chimerax.sh`.** Use its
launcher in place of `chimerax`; the container needs no display either:

```
/path/to/chimerax-1.12/bin/chimerax --offscreen --cmd "open scene.cxs; ...; exit"
```

Things that differ from a window:

- Errors are printed in the terminal instead of the Log panel.
- A session whose volume files have moved opens without those models
  (`Error opening map ... No such file`) and `tomoreveal` then finds no
  tomogram. ChimeraX also looks for the files beside the session file, so
  keeping them in the session's directory is enough.
- The movie's size comes from `preset` or `size`; there is no window to match.

## Disk space while recording

ChimeraX writes every frame as an uncompressed image before encoding: about
2.7 MB per 1280×720 frame and 6 MB per 1920×1080 frame, so a 30 s movie needs
2 to 5 GB. They go to the system temp directory and are removed after
encoding. Point them elsewhere with `--frames-dir DIR` (`framesDir DIR`) or by
setting `TMPDIR` before starting ChimeraX. The directory is created if it
does not exist.

## The scale bar

Off unless asked for (`scalebar auto` or a length). The bar is a flat overlay, so it is true for one camera position: it is
placed for the view the movie opens on, hidden while the camera flies to
another view and placed again there, at the corner of the tomogram that is
furthest right and down on screen. It does not follow a spin or a rock. In a
perspective view its length holds at the depth of the centre of rotation.
`tomoscalebar #1 length 200 label "200 nm"` does the same by hand; a command
script (`.cxc`) that contains it needs `tomoreveal_cmd.py` opened first.

## Limits

- Transparency during a fade is ChimeraX's single-layer blending: where two
  fading surfaces overlap, the nearer one wins.
- The top view assumes the tomogram is not rotated relative to the scene.
- One tomogram per movie.

## Tests

```
pip install -e .[test]
pytest
```

The tests cover the storyboard compiler, the view gallery, the size-fitted
animations, the command line and the volume helpers; they do not start
ChimeraX (one test runs ffmpeg, if it is installed).

## Licence

Apache-2.0, © Kyle Dent. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
ChimeraX is a separate program under its own licence.
