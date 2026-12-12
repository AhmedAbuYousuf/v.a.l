# V.A.L

A personal assistant desktop app (Python core, web UI in a pywebview window). Modules: Projects (kanban boards), Downloader, Splitter, Share (LocalSend) and Extractor (text from images).

## Run it

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

Python 3.11–3.13. The window is a pywebview window that shows the web UI in `val/webui/` using Edge WebView2,
which is built into Windows 10 and 11. `python main.py --debug` opens the web inspector (right-click > Inspect).
`python main.py --classic` still opens the old Tkinter window.

The sidebar's **Tools** list (under Settings) shows a green light for each tool that's up to date and a red one for any that needs attention; click it to open Settings.

On first run open **Settings**, press **Check all**, and install Deno and ffmpeg
(plus a Whisper model from Whisper's **Models** menu if you want transcripts).

## Projects

A projects window with one kanban board per project (it starts with Reading Goals, Software and Personal Goals).

- **New project**: name, description, colour, and how many columns the board starts with (1 to 8), each named.
- **On the board**: click a column's name to rename it; its **…** menu adds a column after it or deletes it
  (its tasks move to the column on the left). **Add column** at the end adds one more (up to 12).
- **Tasks**: **Create task** (or a column's **+**) opens the form: name, description, column, due date, priority,
  tags and attachments (links to files on this PC; drop files on the window while the form is open).
  Click a task to edit or delete it.
- **Moving tasks**: drag a task onto another task to put it just above, or onto a column's empty space to put it
  last. The **‹ ›** buttons move it one column without a mouse.
- Saved automatically to `data/projects/projects.json` (with `projects.json.bak`, refreshed every 10 minutes at most).

## Extractor

Reads the text in photos, scans and screenshots, offline, with Tesseract (over 100 languages).

- **First time:** install Tesseract from Settings > Tools & updates (or the button on the Extractor page). V.A.L
  downloads UB Mannheim's Windows installer and puts it in `data\tools\tesseract`. Windows may ask to allow it.
- **Languages:** "Reads: …" at the top. Tick the languages your images have; each is downloaded once (to
  `data\tools\tessdata`) the first time it's used. "Spot the writing system by itself" turns sideways pages upright
  and tells you when the writing needs a language you haven't ticked.
- **Add images:** click or drop them on the page, or paste one with Ctrl+V. They're read one after another.
- **Open** a result to see what was found (text in wisteria, pictures dashed blue), fix the text, copy it,
  save the pictures (logos, photos, signatures) one by one or as a .zip, and download as:
  **Word** (each line placed where it was, pictures in place, ruled lines and tick boxes as borders, unsure words
  underlined with dots), **Searchable PDF** (the image with selectable text), **Text** or **Markdown**.
  Text edits are used in the Word, Text and Markdown files (if you change the number of lines, the Word file flows
  the text instead of placing it).
- Saved to `downloads\Extractor`. Results are kept in `data\extractor` (the last 40).
- Weaker on handwriting; the Word layout is close to the image but not pixel-perfect.

## Downloader

Paste a link (video, Short, or playlist) → **Look up** → choose → **Download**.

- **Video** at Best / 2160p … 360p, saved as MP4 or MKV. Among equal resolutions MP4/M4A streams are preferred,
  so files play everywhere without re-encoding.
- **Audio only** as MP3, M4A, Opus, or the original stream.
- **Only part of it**: from / to times (`90`, `1:30`, `1:02:03`), cut accurately at those points.
- **YouTube subtitles** (uploaded or auto-generated) in the languages you list (`en`, `en,bn`), saved as .srt
  and optionally put inside the video.
- **Title, thumbnail and chapters** added to the file.
- **Playlists**: whole playlist or only some items (`1-5,8`), saved in a folder named after the playlist.
  One broken video doesn't stop the rest.
- **Transcribe with Whisper** after downloading: writes `<name>.txt` and `<name>.whisper.srt` next to the file.
  Uses an NVIDIA GPU if one is set up, otherwise the CPU.
- **Queue**: downloads run one after another; each row shows progress, speed and time left. Cancel, show the file,
  or see why a download failed.

Your last choices are remembered. Downloads go to the folder set in Settings > Downloads
(default `downloads\` in the project, with a `YouTube` subfolder while "A subfolder for each module" is on).

## Splitter

Cut big recordings into smaller parts without re-encoding: it takes seconds and keeps full quality.
Drop a video onto the window (or press **Choose a video**), then pick:

- **By size**: the largest a part may be (100 / 200 / 350 / 500 MB or your own number). V.A.L works out
  the number of parts, checks every part after cutting, and splits again into more parts if one came out
  too big. 350 MB keeps parts safely under a 400 MB upload limit.
- **Manual**: move through the video (preview, 10-second skips, or type a time), press **Split here** to add
  cuts, untick parts you don't want (they're deleted), ✕ joins a part with the one before.
  Keys work wherever you clicked in the pop-up (not while typing in a text box): **← →** 1 second,
  **↑ ↓** 5 seconds, **Page Up / Down** 1 minute, **Home / End**, **S** splits here. The preview follows
  the marker while you drag or hold a key: small pictures made from the video's keyframes show at once
  (in `data/cache/thumbs`, made in the background when the pop-up opens), and the exact frame
  replaces them as soon as the video has caught up.

Parts are saved **next to the original** or in the **V.A.L folder** (`downloads\Splitter`), always inside a
folder named after the video, as `<name>\<name> - part 01.mp4`, `part 02`, … Splitting the same video again
makes `<name> (2)` instead of overwriting. Without re-encoding a cut can only happen on a keyframe, so each cut lands
on the nearest keyframe at or after the chosen time (usually within a second or two).
The preview plays MP4 (H.264) and WebM; other formats still split, you just type the times.

## Share (LocalSend)

Send and receive files with phones and computers that have the free [LocalSend](https://localsend.org) app,
on the same Wi-Fi. V.A.L speaks LocalSend's own protocol, so it simply shows up in their device list.

- **Receiving**: switch on **Visible** on the Share page (or let it start with V.A.L, Settings > Share).
  When someone sends you something, an Accept / Decline pop-up appears on any page. Tick
  **Always accept from this device** to skip the pop-up next time. Files go to `downloads\LocalSend`
  (folders keep their structure; nothing is overwritten, a second `photo.jpg` becomes `photo (2).jpg`).
  Text and links arrive as messages in Transfers with a **Copy** button.
- **Sending**: drop files or folders on the Share page (or click to choose), pick a device, press **Send**.
  The other device is asked to accept. **Send text or a link instead** sends a message.
- **Not listed?** Make sure LocalSend is open on the other device and on the same Wi-Fi, press the refresh
  button (it also scans the network, for routers that block discovery), or use **Add by IP address**.
- **Safety**: transfers are encrypted (HTTPS with a certificate V.A.L makes once and keeps in `data\share`).
  Turn on **Ask for a PIN before receiving** on shared Wi-Fi so strangers can't send you files.
- The first time it starts, **Windows Firewall asks whether to allow Python on networks**. Allow it on
  **private networks**, or other devices won't be able to reach this PC.
- It uses port 53317 like LocalSend. If the LocalSend app is also open on this PC, V.A.L uses the next free
  port automatically.

## Performance

- Downloads (yt-dlp, and Whisper transcripts after them) run in a separate background process, so a busy
  download can't slow the window down. If that process ever crashes, the job is marked failed and a fresh one
  starts for the next download.
- yt-dlp is loaded in the background at startup, so the first Look up doesn't stall.
- The window asks for updates every 0.4 s only while something is running, every 1.5 s when idle, and every
  5 s while minimised. List rows are updated in place instead of being rebuilt.
- **Settings > Appearance > Reduce visual effects** turns off blur, glows and animations for slower PCs.

## Where things go

V.A.L uses the `data` folder next to the `main.py` you start. To use a different one (for example after moving
the project), run once: `python main.py --data-folder "E:\V.A.L\data"`. It's remembered in
`%APPDATA%\VAL\data-folder.txt` and works whichever copy of V.A.L you start; `--data-folder reset` forgets it.
The console shows the folders in use each time V.A.L starts.
The caches of the tools V.A.L runs (pip, Deno, Hugging Face) go to `data\cache` too, not the C: drive
(unless you've set PIP_CACHE_DIR, DENO_DIR or HF_HOME yourself).

```
downloads/               default download folder
data/                    (or the folder set with: python main.py --data-folder "E:\V.A.L\data")
  settings.json          remembered choices, yt-dlp channel, last-checked time
  tools/bin/             deno, ffmpeg, ffprobe (V.A.L's own copies, used before anything on PATH)
  models/whisper/<name>/ downloaded Whisper models
  share/                 this PC's LocalSend certificate (keeps the same identity between runs)
  projects/              projects.json: your boards (and a .bak copy)
```

## Code layout

```
main.py                              starts the main window
val/config.py                        paths + settings.json
val/modules/downloader/options.py    the user's choices → yt-dlp arguments
val/modules/downloader/engine.py     look up links, run download jobs (progress, cancel, errors)
val/modules/downloader/transcribe.py Whisper → .txt / .srt
val/modules/splitter/engine.py       probe a video (ffprobe), plan and run splits (ffmpeg segment muxer, stream copy)
val/modules/projects/store.py        Projects: checks and saves the boards document
val/modules/share/                   LocalSend: protocol.py (identity, devices), discovery.py (multicast + scan), service.py (receive server, sending)
val/tools/                           tool update checks, Whisper model manager
val/app/window.py                    opens the pywebview window
val/app/api.py                       the Python API the web UI calls (window.pywebview.api.*)
val/webui/                           the UI, no build step: index.html, app.css + matte.css, app.js,
                                     projects.js (boards), sky.js (the zodiac constellation in season)
val/ui/                              the old Tkinter UI (python main.py --classic)
tests/                               pytest, runs offline (yt-dlp is faked)
```

The downloader logic doesn't depend on the UI, so other V.A.L modules can call it directly:

```python
from val.modules.downloader.engine import Job, run_job
from val.modules.downloader.options import DownloadOptions

job = Job(url="https://youtu.be/…", title="", options=DownloadOptions(output_dir="E:/Music", mode="audio"))
run_job(job, on_change=lambda j: print(j.state.value, j.fraction), on_log=print)
print(job.files)
```

## Notes

- After updating yt-dlp or Whisper in Settings, restart V.A.L.
- Age-restricted or "confirm you're not a bot" videos need a signed-in session; that isn't supported yet.
- If V.A.L is later packaged as a single .exe, pip updates won't work from inside it.
