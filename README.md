# Reda Live Editor

Open-source local web editor with a split view: file tree + code editor + live preview.

## Features
- File browser (open folders/files, resizable side tree)
- Color syntax highlighting (CodeMirror, dark theme)
- Live HTML preview (no full refresh; server-side asset path rewrite for `/assets/...` roots)
- Auto-save (debounced) + manual Save (`Ctrl+S`)
- Find/replace in file (`Ctrl+F`)
- Search across project folder (`/api/search`)
- Copy file/folder path buttons
- Layout switch (Split / Stacked) + hide/show file tree
- Image preview for common image formats
- Preview in new tab / reload preview / download current file
- Persistent UI state (layout, widths, last opened file/folder)
- Reserved advertising spaces + ad reservation manager (policy: no adult/drugs/alcohol)
- Availability view for ad slots (shows booked-until / next available date)

## Run
```bash
python3 /home/reda/live-editor/server.py
```
Open: http://127.0.0.1:8765

## Ads / Monetization
- **Current model (like RedaDownloader):** local ad-slot reservations stored in `ads.json`.
- **Security:** by default the app binds to `127.0.0.1` (local-only). If you expose it beyond localhost, set an admin token:
  ```bash
  export REDA_EDITOR_ADMIN_TOKEN="a-strong-secret"
  python3 /home/reda/live-editor/server.py
  ```
  The UI sends it as `X-Admin-Token` when saving/removing reservations.
- **Public availability:** don’t expose the local admin panel publicly. For public users, show a read-only “availability/book this slot” page or accept booking requests server-side for review.
- **$10/month goal (practical):** for a local open-source tool, real ad networks (e.g. Google AdSense) usually require a public website with traffic; a local editor UI won’t qualify. Realistic options: (1) sponsored slot on the project website/GitHub README, (2) 1 sponsor slot in this app’s reserved ad space, (3) GitHub Sponsors/OpenCollective/Ko-fi, (4) affiliate/referral link in docs. Combine small sponsors/donations to reach $10/mo.

## Notes
- Designed for local use on `127.0.0.1`.
- The preview is static-file based; PHP files are shown as source (no PHP runtime execution).
- Ad reservations are stored locally in `ads.json`.

## Links
- Personal: https://ahmedredaelsayed.netlify.app/
- El Fanara: https://elfanara.com/

## License
GPL-3.0 (see `LICENSE`).
