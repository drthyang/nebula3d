- **Fix: the site moved to drthyang.com; the import from the NeXus Viewer and
  a local model on the live site work there again.** GitHub now redirects
  `drthyang.github.io` to `drthyang.com`, so the live console runs at
  `https://drthyang.com/nebula3d/`.
  - **Open in NEBULA3D hung.** The viewer opened the old address; the tab
    landed on `drthyang.com` and answered from there, the viewer dropped the
    answers and never sent the volume, and this app waited on *Waiting for
    the NeXus Viewer to send its volume…*. The fix is in the viewer
    (`js/nebula3d-link.js`: it opens this app on its own site, and takes an
    answer from either address). Here, the import trusts a viewer on
    `https://drthyang.com` as well as on `https://drthyang.github.io`
    (`web/src/api/importHandoff.ts`), for a build served on any other origin.
    Checked in Chromium on the live pair: the volume arrives and loads in
    about 10 s.
  - **A local model on the live site.** The docs said to start Ollama with
    `OLLAMA_ORIGINS="https://drthyang.github.io"`; the page's origin is now
    `https://drthyang.com`, so such an Ollama refuses it. README,
    QUICKSTART, `docs/pilot-setup.md`, `docs/demo-script.md` and the Ollama
    hint's fallback name the new origin, and `docs/pilot-setup.md` says to
    start Ollama again with it. The hint in the console already showed the
    page's own origin.
  - The links in the docs, `CITATION.cff` and the manual's source point at
    `drthyang.com`.
