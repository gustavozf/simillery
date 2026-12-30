# Simillery

A local, browser-based gallery for large photo and video libraries that you search by **what's in them**.
Everything runs on your computer: no cloud, no accounts.

![Searching by description, opening an image, finding the same face, and browsing clusters](docs/images/demo.gif)

| | |
|---|---|
| ![Search results for a description](docs/images/search.webp)<br>**Describe it.** No tags or captions needed. | ![Viewer with detected faces and similar items](docs/images/viewer.webp)<br>**Find this face**, or more like this. |
| ![Cluster map](docs/images/clusters-map.webp)<br>**Clusters** of similar images, as a map or a grid. | ![Galleries](docs/images/galleries.webp)<br>**Folders become galleries.** |

<sub>Every image shown is in the public domain or CC0 ([list with sources](backend/bench/demo_photos.tsv)). The faces are all paintings. The short clips are zooms made from the same photos.</sub>

## Features

**Finding**
- **Search by meaning.** Type "kids playing in snow" (SigLIP 2 image–text embeddings). Or use **Exact** mode for file names, folders, tags and notes.
- **Search with any picture.** Drop, paste or choose an image that is not in your library to find what looks like it, or who is in it.
- **Find this face.** Faces are detected with a rough estimate of age and gender. Click a face in the viewer to find every photo or video with that person.
- **People.** The faces that turn up most, grouped by person. No names needed.
- **More like this.** Every item has a "Similar" button. In the viewer, the **Similar** and **Faces** tabs show the closest images and the closest faces; choose how many in Settings.
- **Minimum similarity.** Hide weak matches while searching (slider above the results, or **Filters**), with your own defaults in Settings.
- **Filters** for type, date, camera, tags, faces (gender, age range), gallery, folder and name. They work the same everywhere, clusters included. **Save** a search to keep it in the sidebar.
- **Clusters.** The whole library is grouped by visual similarity. There are two views: a grid of cluster cards, and a zoomable map.
- **Duplicates.** Exact copies and pictures that look the same, side by side. You choose what leaves the library.

**Organizing**
- **Folders become galleries.** Add one or more folders; every subfolder that holds media is a gallery. The sidebar shows the folder tree, and any subfolder can be left out. Your originals are **never modified**.
- **Timeline** along date-sorted grids, **albums** that do not depend on folders, **favorites, tags, notes, hide**, for one item or a whole selection.
- **Remove from library** takes items out of Simillery only. The files stay on your drive, rescans leave them out, and you can restore them.
- **Moved files and unplugged drives** keep their favorites, tags, notes and albums. **Backup** saves all of those in one small file.

**Viewing**
- Zoom, full screen and slideshow. Videos your browser can't play are converted to a playable copy while you wait.
- **Camera RAW** (CR2, CR3, NEF, ARW, DNG, RAF, ORF, RW2 and others), HEIC and TIFF next to the usual formats.
- A global **blur-all** toggle (`B`), and an optional **PIN**, with a lock button and automatic locking.

**Downloads** with [gallery-dl](https://github.com/mikf/gallery-dl), and [yt-dlp](https://github.com/yt-dlp/yt-dlp) for video sites: paste URLs or import a .txt, watch per-item progress, pause and resume, then **Retry all** to pick up new items in updated galleries. Downloads are indexed automatically.

Otherwise, indexing only runs when you press **Rescan**. The app does not watch folders.

The design rationale (pages, flows, visual direction) is in [`docs/UX_DESIGN.md`](docs/UX_DESIGN.md).

## How it fits together

```
frontend/            React + TypeScript UI (Vite), built once and served by the engine
backend/             Python engine (FastAPI on 127.0.0.1): API + the built UI
  simillery/
    indexer.py       scan → thumbnails/metadata → embeddings ‖ faces (run in parallel)
    models.py        SigLIP 2 / CLIP via open_clip (PyTorch); InsightFace buffalo_l via onnxruntime
    search.py        one query model: text / similar / face + SQL filters + sort
    clusters.py      MiniBatchKMeans over embeddings, live-filtered views, map layout
    people.py        groups faces into people
    duplicates.py    exact and look-alike copies
    shelf.py         removed and missing items: keeps their marks; backup
    playable.py      converts videos that browsers cannot play
    downloads.py     gallery-dl / yt-dlp queue
    db.py            SQLite (WAL) + FTS5 full-text index
    vectors.py       Qdrant in Docker (default, auto-started) or embedded mode
docs/UX_DESIGN.md    UX/UI design
```

- **Images** are embedded from a downscaled thumbnail. A **video** gets one embedding from a 2×2 composite of four sampled frames, so a single inference covers it. Faces are read from two middle frames.
- **Storage:** SQLite holds metadata, tags, notes, favorites and faces. Qdrant holds the vectors and by default runs in Docker: the engine starts a `simillery-qdrant` container itself. **Everything the app generates lives in `data/` inside this repo** (git-ignored): `library.db`, `thumbs/`, `faces/`, `models/` (SigLIP 2 and face weights), `playable/` (converted videos, at most 10 GB), `removed/` (thumbnails of removed items), `qdrant-server/` (the container's storage), `qdrant/` (embedded mode), `downloads/` (gallery-dl), `settings.json` and `browser-token`. Override the folder with `SG_DATA_DIR`; the downloads folder can also be changed in Settings. Deleting `data/` resets the app (your originals are never touched).
- **Security:** the engine only listens on 127.0.0.1. The link the engine opens contains a secret token. Your browser swaps it for a `SameSite=Strict` cookie, and the API refuses requests without it, so other web pages and local programs can't read your library. The token is stored in the data folder (`browser-token`); delete that file to revoke old links. When a PIN is set, the API stays locked until you unlock it.

## Performance

Measured on an Apple M4 Max (16 cores, 48 GB RAM, macOS) with the default model and Qdrant in Docker. Run it on your machine with the [benchmark script](#benchmarks).

**Indexing:** about **21 images per second** for the 290-image demo library (median of 3 runs, images up to 1600 px, model loading excluded). The stages run in parallel, so the slowest one sets the pace:

| Stage | Images per second |
|---|---|
| Thumbnails | 557 |
| SigLIP 2 embeddings (GPU) | 102 |
| Face detection, age and gender (CPU) | 21 |

**Search:** time per query on a synthetic library, median (95th percentile) of 30 queries:

| Query | 100,000 items | 1,000,000 items |
|---|---|---|
| Describe it (text search) | 33 ms (37 ms) | 52 ms (154 ms) |
| More like this | 36 ms (42 ms) | 71 ms (130 ms) |
| More like this, videos only | 33 ms (46 ms) | 185 ms (240 ms) |
| File name (exact) | 0.1 ms (0.1 ms) | 0.2 ms (0.4 ms) |
| Browse, newest first | 9 ms (9 ms) | 97 ms (98 ms) |

The synthetic library has made-up vectors and file names, so this measures speed, not the quality of the results. Indexing and clustering have not been tested on a million real files; at the speed above, indexing that many would take about 13 hours.

## Faces, privacy and responsible use

- **Nothing about your library leaves your computer.** Embeddings, faces and estimates are computed locally and stored in `data/`. The app goes online only to download the models and check for updates to them, to pull the Qdrant image (its usage reporting is switched off), and to fetch the URLs you add on the Downloads page.
- **Face data is sensitive.** `data/` holds face crops and face embeddings, which are biometric data. It is not encrypted, and the PIN only locks the app, not the files. Use disk encryption if others can access your computer. Deleting `data/` deletes all of it.
- **Age and gender are guesses.** They come from a small model that only outputs "male" or "female" and an age, is often wrong, and can be less accurate for some groups of people. In the demo library it labels some copies of the Mona Lisa male. They are there to narrow a search, not to state facts about anyone.
- **A face match is a similarity score, not an identification.** Lookalikes match and the same person can be missed. Don't use it to identify strangers or to make decisions about people.
- **The face models are for non-commercial research only** (see [License](#license)).

## Requirements

- **[Docker Desktop](https://www.docker.com/products/docker-desktop/)**, installed and running, for the Qdrant vector database. The app starts the container itself.
- **[uv](https://docs.astral.sh/uv/)** (it installs the right Python for you)
- **Node.js 18+** and npm, only to build the UI (e.g. via fnm: `frontend/.node-version` pins Node 22)
- A current browser (Chrome, Edge, Firefox or Safari)
- **GPU recommended.** Apple Silicon (Metal/MPS) and NVIDIA (CUDA) are used automatically. CPU works but indexing is much slower, and the app tells you so.
- About **2 GB of disk** for the AI models, which download automatically on first use: SigLIP 2 from Hugging Face and the face models from the InsightFace GitHub releases.

## Setup

**Quick way:** with uv, Node (or fnm) and Docker Desktop installed, run the setup once from the repo folder.

macOS and Linux:

```bash
./setup.sh   # Python + UI libraries, UI build, Qdrant image and container, data folder, AI models (~2 GB)
./run.sh     # start Simillery (rebuilds the UI first)
```

Windows, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1
powershell -ExecutionPolicy Bypass -File run.ps1
```

**After that, start it with a double-click:** `Simillery.command` on macOS, `Simillery.cmd` on Windows, or Simillery in the applications menu on Linux (the setup adds it). Closing the window that opens stops the app. The Windows scripts have not been tried on a real Windows computer yet.

The scripts are safe to run again, and they always use the project's own environment (`backend/.venv`; see [Troubleshooting](#troubleshooting) for external drives on macOS), even if your shell points uv at a shared environment (`UV_PROJECT_ENVIRONMENT`). Or step by step:

The Python side uses [uv](https://docs.astral.sh/uv/). Install it once with `curl -LsSf https://astral.sh/uv/install.sh | sh` (macOS/Linux) or `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"` (Windows).

```bash
# 1. Python engine: creates backend/.venv with Python 3.12 from the lockfile
cd backend
uv sync
```

> **NVIDIA GPU on Windows/Linux:** nothing to edit. `uv sync` picks the packages for your system, and on Windows and Linux those
> run both the image model and the face models on CUDA 13. You need an NVIDIA driver that supports CUDA 13 (580 or newer), but not
> the CUDA toolkit. Without a supported card everything runs on the CPU, though the CUDA packages (several GB) are still downloaded.
> After indexing, **Settings → Hardware** shows what the faces run on. This has not been tested on NVIDIA hardware yet.
>
> **macOS:** the image model uses the Apple Silicon GPU; the face models run on the CPU.

```bash
# 2. Build the UI once (and again after pulling UI changes)
cd ../frontend
npm install
npm run build
```

## Run

```bash
cd backend
uv run simillery
```

This starts the engine and opens Simillery in your browser at http://127.0.0.1:47821. Keep the terminal open while you use it; press Ctrl+C to stop it. Starting it a second time opens the one that is running. On first start, add a folder and press **Start indexing**. The first indexing run also downloads the models.

Options: `--port 8080`, `--no-browser` (just print the link), `--data-dir /some/folder`.

### Working on the UI

```bash
# terminal 1
cd backend && uv run simillery --no-browser
# terminal 2
cd frontend && npm run dev
```

Then open http://localhost:1420/api/auth/login?token=TOKEN, using the token from the link printed in terminal 1. Vite proxies `/api` to the engine and reloads the UI as you edit.

## Using it

| Key | Action |
|---|---|
| `/` | Focus search |
| `B` | Blur / unblur everything |
| `←` `→` `Esc` | Viewer: previous, next, close |
| `F` / `I` | Viewer: face boxes / info panel |
| `S` / `L` | Viewer: find similar / favorite |
| `+` `-` `0` | Viewer: zoom in, zoom out, fit (or scroll, pinch, double-click) |
| `Shift+F` / `Space` | Viewer: full screen / slideshow |
| `Shift`-click, `Cmd/Ctrl+A` | Select several, then Favorite, Tag, Hide, add to an album or remove them together |

- **Rescan** (sidebar or Settings) picks up new, changed and deleted files. Files that moved keep their marks. Deleted files leave the index, and get their marks back if they return.
- **Clusters → Build clusters** after indexing. Rebuild after big changes. Granularity (Coarse / Normal / Fine) controls how many groups you get.
- **Settings → AI model**: SigLIP 2 Base (default), SigLIP 2 SO400M (best quality, needs a strong GPU) or CLIP ViT-B/32 (fastest, good on CPU). Changing the model re-embeds the library on the next rescan.

## Large libraries

- Everything heavy runs as a background job with progress and Cancel. Grids are virtualised and paged, and SQLite has indexes on every filter column.
- **Vectors:** Qdrant runs in Docker by default (HNSW index, [tested with a million vectors](#performance)). The engine runs the equivalent of
  ```bash
  docker run -d --name simillery-qdrant --restart unless-stopped -e QDRANT__TELEMETRY_DISABLED=true -p 127.0.0.1:6333:6333 -v "<repo>/data/qdrant-server:/qdrant/storage" qdrant/qdrant
  ```
  on startup, or `docker start` if the container already exists. If that container is stopped and stores its data anywhere else (for example the `simillery-qdrant` Docker volume used by earlier versions), it is replaced; the old volume is left in place and can be removed with `docker volume rm simillery-qdrant`. If Docker isn't running, the app shows a banner with a **Start Qdrant** button. Browsing keeps working in the meantime. A container that is already running is never replaced; **Settings → Vector database** shows where it stores the vectors.
- **Hard disks:** Qdrant loads the vectors when it starts. From a hard disk that takes about a minute for 200,000 items, and the app waits for it. An SSD is much faster.
  To skip Docker, clear the URL in **Settings → Vector database**. That switches to an embedded store with brute-force search, which suits a few hundred thousand items. Restart the app and rescan afterwards.
- Known limits, marked `shortcut:` in the code: offset paging slows down on very deep pages; clustering keeps all vectors in RAM (about 3 GB per million at 768 dimensions); a rescan keeps the folder's path map in memory. A photo saved as RAW and JPEG shows up twice.

## Benchmarks

```bash
cd backend
uv run python bench/fetch_demo.py ~/simillery-demo          # 290 public-domain images
uv run python bench/benchmark.py index ~/simillery-demo     # indexing speed with the real models
uv run python bench/benchmark.py scale --items 100000       # search times on a synthetic library
```

Both use a temporary folder and a throwaway Qdrant container, so your own library is never touched. Add `--embedded` to run without Docker.

## Tests

```bash
cd backend
uv run pytest     # end-to-end: scan → thumbs → embed/faces → search → clusters → API, PIN
```

The tests use small stand-in models (`SG_FAKE_MODELS=1`) and the embedded vector store, so they run in seconds without downloads or Docker. To run them against a Qdrant server, use `SG_QDRANT_URL=http://localhost:6333 uv run pytest`. `SG_FAKE_MODELS=1` also lets you work on the UI without downloading the real models.

## Troubleshooting

- **"Vector database offline"**: start Docker Desktop, then press **Start Qdrant** in the banner.
- **The browser can't connect**: the engine has stopped. The terminal where you ran `uv run simillery` shows the error.
- **A video doesn't play, or has no sound**: press **Convert** in the viewer. The original is not changed.
- **Some files are not indexed**: **Settings → Library folders** lists them with the reason, and can try them again.
- **macOS, repo on an external drive**: on drives that are not in a Mac format (exFAT, for example), macOS puts hidden `._` files next to every file, which breaks Python packages. `setup.sh` and `run.sh` notice this and keep the Python environment in `~/.local/share/simillery/venv` instead of `backend/.venv`. Start the app with them, not with `uv run` directly. Your library data stays in `data/`.
- **YouTube links fail**: yt-dlp needs a JavaScript program for them. Node 22, which builds the UI, is enough; [Deno](https://deno.com) works too.
- **Downloads fail** for sites that need a login: account and cookie management are intentionally not included.

## License

Simillery's own code is released under the [MIT License](LICENSE). The models and tools it downloads have their own terms:

| Component | License |
|---|---|
| **InsightFace `buffalo_l` face models** | **Non-commercial research use only.** Replace them before any commercial use. |
| SigLIP 2 weights | Apache 2.0 |
| gallery-dl (runs as a separate process) | GPL-2.0 |
| yt-dlp (used by gallery-dl) | Unlicense |
| ffmpeg (from imageio-ffmpeg, a separate process) | GPL |
| LibRaw (via rawpy) | LGPL-2.1 or CDDL-1.0 |

You are responsible for having the right to download and keep whatever you download.
