# Simillery: UX/UI design

This document is the design pass done before implementation. It fixes the
information architecture, the screens, the key flows and the visual direction.
The code in `frontend/` follows it; when the two disagree, update this file.

## 1. Who it is for and what matters

One person with a large, local, messy media library (thousands today, millions
later) who wants to **find things** without organising them by hand.

Design principles, in priority order:

1. **The media is the interface.** Chrome is quiet, dark and neutral so photos
   and videos carry the colour. No decorative gradients, no cards inside cards.
2. **One search box does almost everything.** Typing describes what you want
   ("dog on a beach at sunset"); filters narrow it; "similar" and "this face"
   are just other kinds of query that land in the same results grid.
3. **Every result is one click from "more like this".** Images, faces and
   clusters all lead back into search.
4. **Never surprise the user with their own files.** Originals are read-only;
   the app says so in onboarding and Settings. Nothing is deleted, moved or
   renamed. Indexing only happens when the user presses Rescan (downloads are
   the one exception and say so on the Downloads page).
5. **Privacy at a glance.** A blur toggle is always visible in the top bar and
   on the keyboard (`B`). An optional PIN guards app entry.
6. **Honest about speed.** Hardware is detected on first run. On CPU the app
   shows a persistent, dismissible notice that indexing will be slower.
7. **Scales by default.** Every grid is virtualised, every list is paged, and
   all heavy work is a background job with visible progress.

## 2. Information architecture

```
App
├── Lock screen (only if a PIN is set)
├── Onboarding (only while the library has no folders)
└── Shell
    ├── Top bar: search · filters · blur toggle · indexing status
    ├── Sidebar
    │   ├── Library        (all media)
    │   ├── Galleries      (one per folder that holds media)
    │   ├── Clusters       (Grid | Map)
    │   ├── Favorites
    │   ├── Downloads
    │   ├── Folders        (library roots, each with Rescan)
    │   └── Settings
    ├── Main area          (the page)
    └── Viewer overlay     (opens on top of any grid)
```

A **gallery** is a folder that directly contains at least one image or video.
A **library root** ("folder" in the UI) is an entry point the user added; all
galleries beneath it are discovered on rescan.

## 3. Screens

### 3.1 Top bar (always present)

| Element | Behaviour |
|---|---|
| Search field | Placeholder "Describe what you're looking for…". Enter runs a **semantic** search. A small segmented switch toggles **Semantic / Exact** (Exact = file name, path, tags, notes via full-text). `/` focuses it. |
| Filters button | Opens the filter drawer; shows a count badge of active filters. |
| Query chips | Under the bar, one chip per active query part: text, "Similar to [thumb]", "Face [crop]", each filter. Each chip has ×. "Clear all" at the end. |
| Blur toggle | Eye / eye-off icon. Blurs every thumbnail, the viewer and cluster covers. Persisted. Shortcut `B`. |
| Status pill | Idle: hidden. Working: "Indexing 1,240 / 8,000" with a thin progress ring; click opens the Jobs popover (scan, thumbnails, embeddings, faces, clusters, each with progress and Cancel). |

### 3.2 Filter drawer

One drawer, used by Library, Galleries, Search and Clusters, so filters mean
the same thing everywhere.

- **Type**: Images / Videos
- **Favorites only**, **Show hidden**
- **Date taken**: from / to
- **Camera**: searchable select from known makes/models
- **Tags**: multi-select (match all)
- **Faces**: has faces; gender (any/female/male); estimated age range (two
  number fields; labelled "estimated")
- **Folder**: limit to a library root or gallery
- **Name / path contains**: plain text

Applied filters become chips in the top bar.

### 3.3 Library / Search results / Favorites / Gallery view

These are all the same **Media grid** with a different query.

- Header: title (e.g. "Library", gallery name, "Results for 'red car'"), result
  count, sort menu (Relevance when searching, Date taken, Date added, Name,
  Size), thumbnail size slider.
- Grid: square thumbnails, virtualised rows. Videos show a duration badge;
  favorites a small heart; items with faces nothing (keeps the grid calm).
- Hover: favorite heart and a "Similar" button appear on the tile.
- Selection: click a checkbox on hover, `Shift`-click for ranges, `Cmd/Ctrl+A`.
  With a selection, a bottom action bar appears: Favorite, Tag…, Hide, Clear.
- Empty states always say why and what to do ("No results. Try fewer filters or
  switch to Exact search.").

### 3.4 Galleries

Grid of gallery cards: 2×2 mosaic of the first items, folder name, item count,
parent path in muted text. A name filter and sort (Name, Item count, Recently
modified). Click opens the Gallery view (3.3) scoped to that folder.

### 3.5 Viewer (overlay)

Full-window, dark backdrop. Layout: media centre, info panel right (collapsible
with `I`).

- `←` / `→` move through the grid it was opened from; `Esc` closes.
- **Faces**: boxes are drawn over detected faces (toggle with `F`, on by
  default). Hovering a box shows "Female · ~28". Clicking it runs a **face
  search** and closes the viewer. For videos, faces from sampled frames are
  listed in the info panel as crops (the box positions refer to frames, not the
  playing video).
- Info panel sections: file name and path (with "Show in folder"), date taken,
  camera, dimensions, size, duration; Faces (crops with age/gender, each
  clickable); Tags (chip input with autocomplete); Note (autosaving text area);
  actions: Favorite, Hide, Find similar.

### 3.6 Clusters

Clusters group visually similar media across the whole library. They are
computed by a background job ("Rebuild clusters") and then **filtered live**:
any search text or filter narrows every cluster to its matching members and
hides clusters left empty.

- Tabs: **Grid** | **Map**. A granularity select (Coarse / Normal / Fine) next
  to the Rebuild button.
- Grid: cluster cards (mosaic, member count). Click opens the cluster as a
  gallery (3.3).
- Map: a pannable, zoomable canvas. Each cluster is a circular node showing its
  cover image; node size follows member count; lines link clusters whose
  centres are similar. Hover shows the count, click opens it, scroll zooms,
  drag pans. A small legend explains size and links.

### 3.7 Downloads

Powered by gallery-dl. Top: a multi-line input ("Paste one or more gallery
URLs, one per line") with **Add to queue** and **Import file…** (a .txt with one
URL per line). The destination folder is shown with a link to change it in
Settings. A note: "Downloaded files are indexed automatically."

Queue list, newest first. Each row: URL (truncated), status pill (Queued,
Counting, Downloading, Indexing, Done, Failed), progress bar with "37 / 120
files" (indeterminate while counting), Retry, Remove, expand for the last log
lines. Header actions: **Retry all** (re-runs every item; already-downloaded
files are skipped so only new items in updated galleries are fetched) and
**Clear finished**.

### 3.8 Settings

Sections: Library folders (add, remove, rescan, "Rescan all"); Hardware
(detected device and the CPU notice); AI models (SigLIP 2 / CLIP choice, note that
changing it requires re-embedding); Vector store (Qdrant in Docker by default,
auto-started, with a "Start Qdrant" banner if Docker is down; or embedded); Clusters (granularity); Downloads (folder);
Security (set / change / remove PIN); Appearance (thumbnail size, blur on
start); About (data folder location, read-only promise).

### 3.9 Lock screen and onboarding

- **Lock**: centred PIN field, app name, nothing else. Wrong PIN shakes and
  says "Wrong PIN". No hints.
- **Onboarding** (empty library): three short steps on one page:
  1. "Add a folder", with the read-only promise right under the button. It opens
     the in-app folder browser: places (Home, Pictures, external drives) on the
     left, subfolders on the right, an editable path field, and "Add this folder".
  2. Hardware check result (GPU found / CPU only: slower).
  3. "Start indexing" (the first rescan), then drop into the Library with the
     status pill showing progress. Items appear as soon as thumbnails exist;
     search improves as embeddings finish.

## 4. Key flows

1. **First run**: Onboarding → add folder → Start indexing → Library fills in
   progressively.
2. **Describe and find**: type "kids in snow" → Enter → results grid ordered by
   relevance → open filter drawer → Date 2019–2021 → results narrow.
3. **Find this face**: open an image → click a face box → grid of media with
   that face, best match first; chip "Face [crop]" shows what is being matched.
4. **More like this**: hover a tile → Similar → results; combine with text
   ("…but at night") because text and similar can both be active (vectors are
   averaged).
5. **Explore**: Clusters → Map → zoom into a dense area → click a node → its
   gallery → favorite a few.
6. **Download**: paste URLs → Add → watch progress → Done (auto-indexed) → open
   from the row.
7. **Privacy**: press `B` (blur all) at any time; set a PIN in Settings.

## 5. Visual direction

- **Theme**: dark first (`#0e0f12` background, `#16181d` surfaces, `#1e2128`
  raised). Light theme is out of scope for v1.
- **Accent**: one colour, amber `#f5b544`, used only for the primary action,
  focus rings, selection and progress. Favorites use a soft red `#ff6b81`.
- **Type**: the system UI font stack (offline, native on each OS). 13px base,
  12px meta, 15px titles, 20px page headings. Tabular numbers for counts.
- **Shape**: 6px radius on tiles, 10px on panels, 999px on chips and pills.
- **Spacing**: 4px base grid; 4, 8, 12, 16, 24, 32.
- **Motion**: 120–180ms ease-out for hovers, drawers and the viewer; nothing
  animates on scroll. Respects `prefers-reduced-motion`.
- **Icons**: Lucide, 16px in chrome, 18px in the viewer.
- **Accessibility**: every icon button has a label and tooltip; visible focus
  ring; full keyboard use of grid, viewer and dialogs; text contrast ≥ 4.5:1.

## 6. Keyboard map

| Key | Action |
|---|---|
| `/` | Focus search |
| `B` | Toggle blur all |
| `F` | Toggle face boxes (viewer) |
| `I` | Toggle info panel (viewer) |
| `S` | Find similar (viewer) |
| `L` | Favorite (viewer) |
| `←` `→` | Previous / next (viewer) |
| `Esc` | Close viewer / drawer / clear selection |

## 7. Out of scope for v1

Person naming, map/GPS, editing or deleting originals, folder watching,
login/cookie management for downloads, light theme, multi-user.
