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

## 8. Phase 1 additions: a safe library

**Rule:** nothing the user made (favorites, tags, notes, hidden) disappears because a file did.

- **Drive not connected.** A folder that is missing, or empty although the index has items in it, is skipped by a
  rescan and nothing in it changes. The sidebar shows an unplug icon instead of Rescan; the job list says "… is not
  connected. Nothing was changed." Its items can still be browsed and searched. In the viewer the thumbnail stands in
  for the original, with a line saying why. If the folder is somewhere else now (new drive letter, renamed drive),
  Settings offers **Change location…**, which keeps every entry.
- **Moved or renamed files** keep their entry, and with it everything the user made and all AI data. There is no UI for
  it: it just works. When a file is gone for good, its favorites, tags and note are kept aside and come back if the
  file does.
- **Remove from library** (selection bar and viewer). A dialog says how many items, that the files stay on the drive,
  and that rescans will skip them. Afterwards a toast offers **Undo**.
- **Removed items** (Settings → Library folders → "Removed items (N)"): a grid of what was removed. Select → Restore,
  or Restore all. Restoring brings back favorites, tags and note, and indexes the file again.
- **Duplicates** (sidebar, under Clusters). Tabs **Exact copies** | **Look-alikes**. "Find duplicates" runs as a
  background job. Each group is a row of tiles with dimensions, size and folder. One tile is marked **Keep** (the
  largest); clicking a tile switches it between Keep and Remove, and at least one always stays. The magnifier compares
  the group in the viewer. Actions per group: **Remove N from library**, **Not duplicates**. For exact copies only:
  **Remove all extra copies**. Look-alikes are always reviewed one group at a time. Favorites, tags and notes of the
  removed copies move to the kept one.

## 9. Phase 2 additions: everyday control

- **Selecting.** `Cmd/Ctrl+A`, or "Select all N" in the selection bar, selects the whole result, loaded or not. A
  `Shift`-click range may also cross parts that are not loaded.
- **Selection bar** shows only what can be done: Favorite and/or Unfavorite, Tags…, Hide and/or Unhide, Remove….
  **Tags…** opens a dialog with the tags already on the selection (with counts, × removes a tag from all of them) and a
  field to add new ones; nothing changes until Apply.
- **Hidden items** (filter drawer): Not shown | Shown too | Only hidden. Select → Unhide works there.
- **Sort direction**: an arrow button next to every sort menu. Not for Relevance and Shuffle, which have none.
- **Files with problems** (`#/problems`, from the background work popover and Settings → Library folders): name, folder,
  the reason in plain words, and Try again, Show in folder and Remove from library; Try all again on top.
- **Backup** (Settings): "Download backup" saves favorites, tags, notes and hidden marks as one JSON file. "Restore
  from a backup…" adds them back, matching files by place, then by content. It never takes anything away. Marks for
  files that are not in the library yet wait for them.
- **Blur** stays as it was after a reload, and the cluster map is blurred in every browser.

## 10. Phase 3 additions: viewer and search

- **Zoom** (images): scroll or pinch zooms at the pointer, double-click switches between fit and actual size, drag
  moves the picture, `+` `-` `0` on the keyboard, and zoom buttons in the viewer's top bar. Face boxes move along. The
  next image starts fitted again.
- **Full screen**: button or `Shift+F`. The info panel closes and comes back on leaving.
- **Slideshow**: play button or `Space`. Images stay for a few seconds (Settings → Appearance), videos play to the end,
  and after the last item it starts over. The controls fade when the mouse rests. Any other viewer key still works.
- **Videos the browser can't play** are converted while a progress bar shows; stepping to another item stops it. The
  playable copy is kept in the data folder (at most 10 GB, oldest go first), the original is untouched. A "Convert"
  button covers the cases a browser does not report, such as missing sound.
- **Search with an image from outside**: the image button in the search field, dropping a file anywhere on the window,
  or pasting one. The result is an ordinary similarity search with a "Similar to your image" chip. When the image has
  faces, they stand next to the chip; clicking one searches for that face. The image is not added to the library and
  is forgotten when the app closes.
- **More results**: similarity searches start with the best 2,000. At the end of the grid, "Show more" goes on to
  10,000, 50,000 and 100,000, keeping the place in the list.
- **Small gaps**: a finished download has an Open button; the filters can pick a gallery; the camera list has a search
  box and no limit.

New keys in the viewer: `+` `-` `0` zoom, `Shift+F` full screen, `Space` slideshow.

## 11. Phase 4 additions: organizing

- **People**: the faces that turn up most, as round pictures with the number of items, most frequent first. There are no
  names. "Find people" groups all faces in the background; new faces since then are announced with an Update button. A
  person opens as an ordinary grid, with a button to search for that face (which also finds weaker matches).
- **Folder tree**: the folders in the sidebar open into their subfolders with counts. Choosing one shows everything in
  it, at any depth. It is a filter like the others, so it combines with search.
- **Timeline**: when a grid is sorted by date, a rail on its right shows the years at their place in the list. Pointing
  at it names the month, clicking goes there. A marker shows where you are.
- **Albums**: collections that do not depend on folders; an item can be in several. Add from the selection bar or the
  viewer. Deleting an album never deletes items. Album membership is kept like tags: it survives moved files, removing
  and restoring, and is in the backup.
- **Saved searches**: "Save search" next to the active search chips keeps text, filters and similar-to under a name in
  the sidebar. Saving under an existing name replaces it.
- **Tag manager** (Settings → Manage tags): rename and delete. Renaming to a tag that exists merges the two, after asking.

## 12. Phase 5 additions: files and downloads

- **Videos have dates and cameras**: read from the file like for photos, so the date filter, the timeline and the camera
  filter include them. Videos indexed earlier are filled in on the next rescan, without analysing them again.
- **Camera RAW** (CR2, CR3, NEF, ARW, DNG, RAF, ORF, RW2 and others) is indexed like any image, using the preview the
  camera stored in the file. The viewer shows that preview.
- **Leaving folders out**: a button next to a subfolder in the sidebar, or Settings → Library folders. Its items leave
  the library, their favorites, tags, notes and albums are kept and come back when the folder is included again.
- **Video sites**: links that gallery-dl does not know are tried with yt-dlp.
- **Pausing downloads**: per item and for all. Going on continues where it stopped; paused items stay paused after a restart.

## 13. Phase 6 additions: the app around it

- **Lock now**: a lock button at the top right, shown when a PIN is set. It locks every open tab.
- **Lock by itself**: Settings → Security, after 1, 5, 15, 30 or 60 minutes without mouse or keyboard. A playing video
  or slideshow counts as use. After the computer slept for longer than that, the app is locked when it wakes up.
- **Starting without a terminal command**: double-click `Simillery.command` (macOS) or `Simillery.cmd` (Windows); on Linux
  the setup adds Simillery to the applications menu. A window with the engine's messages opens; closing it stops the
  app. Starting it a second time opens the one that already runs.
- **Windows setup**: `setup.ps1` does what `setup.sh` does.
