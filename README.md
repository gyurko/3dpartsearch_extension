# PartSearch

Search Printables, MakerWorld, Thingiverse, Thangs, GrabCAD, Cults3D and MyMiniFactory at once,
with thumbnail grids, image galleries and an in-browser 3D viewer (STL / 3MF / OBJ).

## Chrome extension (recommended)
1. Open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and select the `extension/` folder.
3. Search any of these ways:
   - click the toolbar icon
   - type **`3d`** + Space in the address bar, then your query
   - highlight text on any page, right-click, then **Search 3D models for "…"**

API keys (optional, for Thingiverse, Cults3D and MyMiniFactory) go under **⚙ Settings**.

## Standalone (no extension)
```
python3 local-server/partsearch.py
```
Opens http://127.0.0.1:8765. Python 3.8+, no packages. Keys are saved in `local-server/partsearch_config.json`.

## Development
See `CLAUDE.md` for the architecture, the per-site backend notes and the fix-a-broken-site workflow.
```
npm install && npm run build && npm test
```
