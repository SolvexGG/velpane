# FX & Motion Studio

Desktop Dashboard includes an optional **FX & Motion Studio** inside `dashboard-settings` designed for higher-end PCs while keeping **0% idle overhead** on low-spec hardware.

## Performance Guarantee

All heavy visual effects are **disabled by default** (`performance_profile: "low_spec"`):

- No background FX timer runs when all effects are off.
- Transient physics effects (**Click Jelly** and **Mouse Water Ripples**) automatically stop their render timer once energy or ripples decay to rest.
- **Auto-Pause on Fullscreen** suspends active FX automatically when fullscreen apps or games are detected.

## Studio Tabs

| Tab | Capabilities |
| :--- | :--- |
| **3D & Physics** | Cursor-tracking or ambient 3D perspective card tilt, extruded 3D rim depth, parallax drop shadow, holographic specular glare, click jelly/wobbly spring physics, and mouse water ripples with optional caustics. |
| **Backdrop & Media** | 7 procedural Cairo shaders (`starfield`, `matrix_rain`, `aurora_waves`, `plasma_mesh`, `floating_particles`, `cyber_grid`, `sakura_snow`), custom static images, native animated GIF/WebP playback, looping `.mp4`/`.webm`/`.mkv` video backdrops, and floating PNG/GIF stickers. |
| **Curve Graph** | Interactive Cairo Cubic Bézier (`P1`/`P2` handles) and analytical Spring physics (`mass`, `stiffness`, `damping`) editor with live preview and independent per-element animation curve bindings. |
| **Per-Section Studio** | Independent background tint, opacity, border accent, radius, and padding overrides (`.sec-card-<key>`) for each of the 7 widget sections. |

## Optional Dependencies

- **Static images & animated GIFs**: Native via GTK3 `GdkPixbuf` (no extra packages).
- **Looping video backdrops (`.mp4`, `.webm`, `.mkv`)**: Requires `ffmpeg` (`sudo apt install ffmpeg`).
