"""Zero-dependency OpenGL 3.3 Gtk.GLArea GPU shader renderer for Desktop Dashboard.

Offloads the entire frosted card, glass sheen, cursor spotlight, neon refresh sweep,
proximity RGB edge glow, and exponential SDF Neon Outer Bloom + audio-reactive
Prism Perimeter Aura onto the GPU via direct ctypes libGL bindings.
Falls back cleanly to Cairo if OpenGL 3.3 is unavailable on the host driver.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import time
from typing import Any, Callable

from .audiovis import NUM_BANDS

GL_FLOAT = 0x1406
GL_FALSE = 0
GL_TRIANGLE_STRIP = 0x0005
GL_COLOR_BUFFER_BIT = 0x00004000
GL_ARRAY_BUFFER = 0x8892
GL_STATIC_DRAW = 0x88E4
GL_FRAGMENT_SHADER = 0x8B30
GL_VERTEX_SHADER = 0x8B31
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82

CARD_VERT_SHADER = """#version 330 core
layout(location = 0) in vec2 a_pos;
out vec2 v_uv;
void main() {
    v_uv = a_pos * 0.5 + 0.5;
    gl_Position = vec4(a_pos, 0.0, 1.0);
}
"""

CARD_FRAG_SHADER = """#version 330 core
in vec2 v_uv;
out vec4 fragColor;

uniform vec2 u_res;
uniform float u_pad;
uniform float u_radius;
uniform float u_time;
uniform vec3 u_bg_rgb;
uniform vec3 u_a1_rgb;
uniform vec3 u_a2_rgb;
uniform vec3 u_bd_rgb;
uniform float u_opacity;
uniform float u_border_w;
uniform vec4 u_flags;       // x=border_glow, y=rgb_edge_glow, z=glass_sheen, w=cursor_spotlight
uniform vec4 u_flags2;      // x=neon_sweep, y=anim_progress, z=perim_active, w=perim_blend
uniform vec3 u_hover;       // x, y (px, top-left origin), z=active (0/1)
uniform vec3 u_energy;      // bass, mid, high
uniform float u_bands[24];

float sdRoundedBox(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}

vec3 prism_palette(float t) {
    vec3 c0 = vec3(0.96, 0.25, 0.37); // Rose #F43F5E (bass)
    vec3 c1 = vec3(0.66, 0.33, 0.97); // Violet #A855F7
    vec3 c2 = vec3(0.22, 0.74, 0.97); // Cyan #38BDF8 (mids)
    vec3 c3 = vec3(0.20, 0.83, 0.60); // Emerald #34D399
    vec3 c4 = vec3(0.98, 0.57, 0.24); // Amber #FB923C (highs)
    float u = fract(t) * 5.0;
    if (u < 1.0) return mix(c0, c1, u);
    if (u < 2.0) return mix(c1, c2, u - 1.0);
    if (u < 3.0) return mix(c2, c3, u - 2.0);
    if (u < 4.0) return mix(c3, c4, u - 3.0);
    return mix(c4, c0, u - 4.0);
}

float zone_avg(int i0, int i1) {
    float s = 0.0;
    for (int i = i0; i < i1; ++i) {
        s += u_bands[i];
    }
    return s / float(max(1, i1 - i0));
}

float sample_zone_amp(float y_bot_to_top) {
    float z0 = min(1.0, zone_avg(0, 5) * 1.15);
    float z1 = min(1.0, zone_avg(5, 10) * 1.10);
    float z2 = min(1.0, zone_avg(10, 15) * 1.10);
    float z3 = min(1.0, zone_avg(15, 20) * 1.10);
    float z4 = min(1.0, zone_avg(20, 24) * 1.15);
    float u = clamp(y_bot_to_top, 0.0, 1.0) * 4.0;
    if (u < 1.0) return mix(z0, z1, u);
    if (u < 2.0) return mix(z1, z2, u - 1.0);
    if (u < 3.0) return mix(z2, z3, u - 2.0);
    return mix(z3, z4, u - 3.0);
}

void main() {
    // Pixel coords with top-left origin to match GTK/Cairo coordinates
    vec2 px = vec2(v_uv.x * u_res.x, (1.0 - v_uv.y) * u_res.y);
    vec2 half_size = max(vec2(10.0), (u_res - vec2(2.0 * u_pad)) * 0.5);
    vec2 center = u_res * 0.5;
    float r = clamp(u_radius, 0.0, min(half_size.x, half_size.y));

    // Exact signed distance to the rounded card border (d < 0 inside, d > 0 outside)
    float d = sdRoundedBox(px - center, half_size, r);
    float card_mask = 1.0 - smoothstep(-0.75, 0.75, d);

    float y_bt = clamp((u_res.y - u_pad - px.y) / max(1.0, u_res.y - 2.0 * u_pad), 0.0, 1.0);
    float perim_active = u_flags2.z;
    float perim_blend = u_flags2.w;
    float t_shift = u_time * (0.04 + u_energy.x * 0.06);

    float z_amp = sample_zone_amp(y_bt) * perim_blend;
    vec3 prism_col = prism_palette(y_bt * 0.85 + t_shift);
    vec3 static_prism = prism_palette(y_bt * 0.72);
    vec3 theme_grad = mix(u_a1_rgb, u_a2_rgb, y_bt);

    // 1) Exponential SDF Neon Outer Bloom radiating smoothly outward onto the desktop
    vec3 out_rgb = vec3(0.0);
    float out_a = 0.0;
    if (u_pad > 4.0 && (u_flags.x > 0.5 || perim_active > 0.5)) {
        float dist_out = max(0.0, d);
        // Smooth fade to zero right before window edge so zero hard clipping occurs
        float edge_fade = smoothstep(u_pad, u_pad * 0.25, dist_out);
        float exp_glow = exp(-dist_out * (0.28 - 0.06 * u_energy.x * perim_blend)) * edge_fade;

        vec3 bloom_col = (perim_active > 0.5)
            ? prism_col
            : ((u_flags.y > 0.5) ? static_prism : theme_grad);
        float bloom_str = (perim_active > 0.5)
            ? (0.14 + 0.62 * pow(z_amp, 0.85))
            : 0.28;
        float ba = clamp(exp_glow * bloom_str, 0.0, 0.85);
        out_rgb += bloom_col * ba;
        out_a = max(out_a, ba);
    }

    // 2) Frosted dark card interior + glass sheen + cursor spotlight + refresh sweep + inward audio bleed
    if (card_mask > 0.001) {
        vec3 card_rgb = u_bg_rgb;
        float card_a = u_opacity;

        // Top glass specular sheen
        if (u_flags.z > 0.5) {
            float sheen_h = min(110.0, half_size.y * 0.7);
            float sy = clamp((px.y - u_pad) / max(1.0, sheen_h), 0.0, 1.0);
            float sheen = (1.0 - sy) * 0.08;
            card_rgb += vec3(sheen);
        }

        // Cursor spotlight on hover
        if (u_flags.w > 0.5 && u_hover.z > 0.5) {
            float hd = length(px - u_hover.xy);
            float s_mask = clamp(1.0 - hd / 145.0, 0.0, 1.0);
            s_mask = s_mask * s_mask;
            vec3 s_col = (u_flags.y > 0.5)
                ? mix(vec3(0.22, 0.74, 0.97), vec3(0.96, 0.25, 0.42), s_mask)
                : u_a1_rgb;
            card_rgb += s_col * (0.15 * s_mask);
        }

        // Neon sweep bar during refresh animation
        float anim_p = u_flags2.y;
        if (u_flags2.x > 0.5 && anim_p > 0.001 && anim_p < 0.999) {
            float sx = px.x - u_pad;
            float sy = px.y - u_pad;
            float sweep_w = (u_res.x - 2.0 * u_pad) * anim_p;
            if (sy >= 0.0 && sy <= 3.5 && sx >= 0.0 && sx <= sweep_w) {
                float sa = sin(anim_p * 3.14159265) * 0.95;
                vec3 sg = mix(u_a1_rgb, u_a2_rgb, sx / max(1.0, sweep_w));
                card_rgb = mix(card_rgb, sg, sa);
            }
        }

        // Soft inward neon bleed when audio perimeter is active
        if (perim_active > 0.5 && d <= 0.0) {
            float in_glow = exp(d * 0.14) * (0.04 + 0.30 * pow(z_amp, 1.05));
            card_rgb += prism_col * in_glow;
        }

        // Composite card over outer bloom (premultiplied)
        float src_a = card_a * card_mask;
        vec3 src_rgb = card_rgb * src_a;
        out_rgb = src_rgb + out_rgb * (1.0 - src_a);
        out_a = src_a + out_a * (1.0 - src_a);
    }

    // 3) Crisp gradient core border stroke right on d == 0
    if (u_border_w > 0.0) {
        float bw = max(0.8, u_border_w * 0.65);
        float core_line = 1.0 - smoothstep(bw - 0.55, bw + 0.65, abs(d));
        if (core_line > 0.001) {
            vec3 b_col = u_bd_rgb;
            float b_a = 0.28;
            if (perim_active > 0.5) {
                b_col = prism_col;
                b_a = 0.18 + 0.80 * pow(z_amp, 0.80);
                // Smooth radial hotspots on Bass (bottom) and Treble (top)
                float d_bot = length(px - vec2(center.x, u_res.y - u_pad));
                float d_top = length(px - vec2(center.x, u_pad));
                float h_bot = clamp(1.0 - d_bot / max(80.0, u_res.x * 0.45), 0.0, 1.0) * u_energy.x * perim_blend;
                float h_top = clamp(1.0 - d_top / max(80.0, u_res.x * 0.42), 0.0, 1.0) * u_energy.z * perim_blend;
                b_col += vec3(0.45) * max(h_bot, h_top);
                b_a = min(1.0, b_a + 0.35 * max(h_bot, h_top));
            } else if (u_flags.x > 0.5 && u_flags.y > 0.5) {
                b_col = static_prism;
                b_a = 0.72;
            }
            float la = core_line * b_a;
            out_rgb = clamp(out_rgb + b_col * la, 0.0, 1.0);
            out_a = max(out_a, la);
        }
    }

    // 4) Proximity-reactive RGB boundary glow when mouse nears outer edge
    if (u_flags.y > 0.5 && u_hover.z > 0.5) {
        float hd = length(px - u_hover.xy);
        if (hd < 125.0) {
            float prox = (1.0 - hd / 125.0);
            float rim = exp(-abs(d) * 0.55) * prox * 0.85;
            vec3 rcol = prism_palette((px.x / max(1.0, u_res.x)) * 0.5 + (1.0 - y_bt) * 0.5);
            out_rgb = clamp(out_rgb + rcol * rim, 0.0, 1.0);
            out_a = max(out_a, rim);
        }
    }

    // Premultiplied RGBA output required by GTK3 Gtk.GLArea(has_alpha=True)
    out_a = clamp(out_a, 0.0, 1.0);
    fragColor = vec4(clamp(out_rgb, 0.0, out_a), out_a);
}
"""


class _GLBindings:
    """Minimal ctypes OpenGL 3.3 loader using libGL.so.1 + glXGetProcAddressARB."""

    def __init__(self) -> None:
        lib_name = ctypes.util.find_library("GL") or "libGL.so.1"
        self._lib = ctypes.CDLL(lib_name)
        self._get_proc = self._lib.glXGetProcAddressARB
        self._get_proc.argtypes = [ctypes.c_char_p]
        self._get_proc.restype = ctypes.c_void_p

        self.glClearColor = self._lib.glClearColor
        self.glClearColor.argtypes = [ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
        self.glClear = self._lib.glClear
        self.glClear.argtypes = [ctypes.c_uint]
        self.glDrawArrays = self._lib.glDrawArrays
        self.glDrawArrays.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_int]

        self.glCreateShader = self._fn(b"glCreateShader", ctypes.c_uint, [ctypes.c_uint])
        self.glShaderSource = self._fn(
            b"glShaderSource",
            None,
            [ctypes.c_uint, ctypes.c_int, ctypes.POINTER(ctypes.c_char_p), ctypes.POINTER(ctypes.c_int)],
        )
        self.glCompileShader = self._fn(b"glCompileShader", None, [ctypes.c_uint])
        self.glGetShaderiv = self._fn(
            b"glGetShaderiv", None, [ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_int)]
        )
        self.glDeleteShader = self._fn(b"glDeleteShader", None, [ctypes.c_uint])
        self.glCreateProgram = self._fn(b"glCreateProgram", ctypes.c_uint, [])
        self.glAttachShader = self._fn(b"glAttachShader", None, [ctypes.c_uint, ctypes.c_uint])
        self.glLinkProgram = self._fn(b"glLinkProgram", None, [ctypes.c_uint])
        self.glGetProgramiv = self._fn(
            b"glGetProgramiv", None, [ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_int)]
        )
        self.glDeleteProgram = self._fn(b"glDeleteProgram", None, [ctypes.c_uint])
        self.glUseProgram = self._fn(b"glUseProgram", None, [ctypes.c_uint])
        self.glGetUniformLocation = self._fn(b"glGetUniformLocation", ctypes.c_int, [ctypes.c_uint, ctypes.c_char_p])
        self.glUniform1f = self._fn(b"glUniform1f", None, [ctypes.c_int, ctypes.c_float])
        self.glUniform2f = self._fn(b"glUniform2f", None, [ctypes.c_int, ctypes.c_float, ctypes.c_float])
        self.glUniform3f = self._fn(
            b"glUniform3f", None, [ctypes.c_int, ctypes.c_float, ctypes.c_float, ctypes.c_float]
        )
        self.glUniform4f = self._fn(
            b"glUniform4f", None, [ctypes.c_int, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
        )
        self.glUniform1fv = self._fn(
            b"glUniform1fv", None, [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_float)]
        )
        self.glGenVertexArrays = self._fn(
            b"glGenVertexArrays", None, [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
        )
        self.glBindVertexArray = self._fn(b"glBindVertexArray", None, [ctypes.c_uint])
        self.glDeleteVertexArrays = self._fn(
            b"glDeleteVertexArrays", None, [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
        )
        self.glGenBuffers = self._fn(b"glGenBuffers", None, [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)])
        self.glBindBuffer = self._fn(b"glBindBuffer", None, [ctypes.c_uint, ctypes.c_uint])
        self.glBufferData = self._fn(
            b"glBufferData", None, [ctypes.c_uint, ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint]
        )
        self.glDeleteBuffers = self._fn(b"glDeleteBuffers", None, [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)])
        self.glEnableVertexAttribArray = self._fn(b"glEnableVertexAttribArray", None, [ctypes.c_uint])
        self.glVertexAttribPointer = self._fn(
            b"glVertexAttribPointer",
            None,
            [ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_ubyte, ctypes.c_int, ctypes.c_void_p],
        )

    def _fn(self, name: bytes, restype: Any, argtypes: list[Any]) -> Any:
        addr = self._get_proc(name)
        if not addr:
            raise RuntimeError(f"Missing OpenGL symbol: {name.decode('ascii', 'ignore')}")
        fn = ctypes.CFUNCTYPE(restype, *argtypes)(addr)
        return fn


def create_gpu_card_background(
    Gtk: Any,
    state_provider: Callable[[], dict[str, Any]],
    on_fallback: Callable[[], None],
) -> Any | None:
    """Create a Gtk.GLArea GPU background widget, or return None if OpenGL cannot load."""
    try:
        gl = _GLBindings()
    except Exception:  # noqa: BLE001
        return None

    class GPUCardBackground(Gtk.GLArea):
        def __init__(self) -> None:
            super().__init__()
            self.set_has_alpha(True)
            self.set_auto_render(False)
            self.set_required_version(3, 3)
            self.gl_ready: bool = False
            self._prog: int = 0
            self._vao: int = 0
            self._vbo: int = 0
            self._locs: dict[str, int] = {}
            self._bands_arr = (ctypes.c_float * NUM_BANDS)()
            self._t0: float = time.monotonic()
            self.connect("realize", self._on_realize)
            self.connect("render", self._on_render)
            self.connect("unrealize", self._on_unrealize)

        def _compile(self, shader_type: int, src: str) -> int:
            sid = int(gl.glCreateShader(shader_type))
            raw = src.encode("utf-8")
            c_ptr = ctypes.c_char_p(raw)
            c_len = ctypes.c_int(len(raw))
            gl.glShaderSource(sid, 1, ctypes.byref(c_ptr), ctypes.byref(c_len))
            gl.glCompileShader(sid)
            ok = ctypes.c_int(0)
            gl.glGetShaderiv(sid, GL_COMPILE_STATUS, ctypes.byref(ok))
            if not ok.value:
                gl.glDeleteShader(sid)
                return 0
            return sid

        def _on_realize(self, area: Any) -> None:
            try:
                area.make_current()
                if area.get_error() is not None:
                    self._fail()
                    return
                vs = self._compile(GL_VERTEX_SHADER, CARD_VERT_SHADER)
                fs = self._compile(GL_FRAGMENT_SHADER, CARD_FRAG_SHADER)
                if not vs or not fs:
                    if vs:
                        gl.glDeleteShader(vs)
                    if fs:
                        gl.glDeleteShader(fs)
                    self._fail()
                    return
                prog = int(gl.glCreateProgram())
                gl.glAttachShader(prog, vs)
                gl.glAttachShader(prog, fs)
                gl.glLinkProgram(prog)
                gl.glDeleteShader(vs)
                gl.glDeleteShader(fs)
                ok = ctypes.c_int(0)
                gl.glGetProgramiv(prog, GL_LINK_STATUS, ctypes.byref(ok))
                if not ok.value:
                    gl.glDeleteProgram(prog)
                    self._fail()
                    return
                self._prog = prog

                vao = ctypes.c_uint(0)
                vbo = ctypes.c_uint(0)
                gl.glGenVertexArrays(1, ctypes.byref(vao))
                gl.glGenBuffers(1, ctypes.byref(vbo))
                self._vao = int(vao.value)
                self._vbo = int(vbo.value)
                verts = (ctypes.c_float * 8)(-1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0)
                gl.glBindVertexArray(self._vao)
                gl.glBindBuffer(GL_ARRAY_BUFFER, self._vbo)
                gl.glBufferData(GL_ARRAY_BUFFER, ctypes.sizeof(verts), verts, GL_STATIC_DRAW)
                gl.glEnableVertexAttribArray(0)
                gl.glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, None)
                gl.glBindVertexArray(0)

                for uname in (
                    "u_res",
                    "u_pad",
                    "u_radius",
                    "u_time",
                    "u_bg_rgb",
                    "u_a1_rgb",
                    "u_a2_rgb",
                    "u_bd_rgb",
                    "u_opacity",
                    "u_border_w",
                    "u_flags",
                    "u_flags2",
                    "u_hover",
                    "u_energy",
                    "u_bands",
                ):
                    self._locs[uname] = int(gl.glGetUniformLocation(self._prog, uname.encode("ascii")))
                self.gl_ready = True
            except Exception:  # noqa: BLE001
                self._fail()

        def _fail(self) -> None:
            self.gl_ready = False
            self.hide()
            on_fallback()

        def _on_unrealize(self, area: Any) -> None:
            try:
                area.make_current()
                if self._prog:
                    gl.glDeleteProgram(self._prog)
                    self._prog = 0
                if self._vbo:
                    b = ctypes.c_uint(self._vbo)
                    gl.glDeleteBuffers(1, ctypes.byref(b))
                    self._vbo = 0
                if self._vao:
                    v = ctypes.c_uint(self._vao)
                    gl.glDeleteVertexArrays(1, ctypes.byref(v))
                    self._vao = 0
            except Exception:  # noqa: BLE001
                pass
            self.gl_ready = False

        def _on_render(self, area: Any, _ctx: Any) -> bool:
            gl.glClearColor(0.0, 0.0, 0.0, 0.0)
            gl.glClear(GL_COLOR_BUFFER_BIT)
            if not self.gl_ready or not self._prog:
                return True
            alloc = area.get_allocation()
            w, h = float(max(1, alloc.width)), float(max(1, alloc.height))
            st = state_provider()

            gl.glUseProgram(self._prog)
            locs = self._locs
            if locs["u_res"] >= 0:
                gl.glUniform2f(locs["u_res"], w, h)
            if locs["u_pad"] >= 0:
                gl.glUniform1f(locs["u_pad"], float(st["pad"]))
            if locs["u_radius"] >= 0:
                gl.glUniform1f(locs["u_radius"], float(st["radius"]))
            if locs["u_time"] >= 0:
                gl.glUniform1f(locs["u_time"], time.monotonic() - self._t0)
            bg = st["bg_rgb"]
            a1 = st["a1_rgb"]
            a2 = st["a2_rgb"]
            bd = st["bd_rgb"]
            if locs["u_bg_rgb"] >= 0:
                gl.glUniform3f(locs["u_bg_rgb"], bg[0], bg[1], bg[2])
            if locs["u_a1_rgb"] >= 0:
                gl.glUniform3f(locs["u_a1_rgb"], a1[0], a1[1], a1[2])
            if locs["u_a2_rgb"] >= 0:
                gl.glUniform3f(locs["u_a2_rgb"], a2[0], a2[1], a2[2])
            if locs["u_bd_rgb"] >= 0:
                gl.glUniform3f(locs["u_bd_rgb"], bd[0], bd[1], bd[2])
            if locs["u_opacity"] >= 0:
                gl.glUniform1f(locs["u_opacity"], float(st["opacity"]))
            if locs["u_border_w"] >= 0:
                gl.glUniform1f(locs["u_border_w"], float(st["border_w"]))
            if locs["u_flags"] >= 0:
                gl.glUniform4f(
                    locs["u_flags"],
                    1.0 if st["border_glow"] else 0.0,
                    1.0 if st["rgb_edge_glow"] else 0.0,
                    1.0 if st["glass_sheen"] else 0.0,
                    1.0 if st["cursor_spotlight"] else 0.0,
                )
            if locs["u_flags2"] >= 0:
                gl.glUniform4f(
                    locs["u_flags2"],
                    1.0 if st["neon_sweep"] else 0.0,
                    float(st["anim_progress"]),
                    1.0 if st["perim_active"] else 0.0,
                    float(st["perim_blend"]),
                )
            hv = st["hover_pos"]
            if locs["u_hover"] >= 0:
                if hv is not None:
                    gl.glUniform3f(locs["u_hover"], float(hv[0]), float(hv[1]), 1.0)
                else:
                    gl.glUniform3f(locs["u_hover"], 0.0, 0.0, 0.0)
            en = st["energy"]
            if locs["u_energy"] >= 0:
                gl.glUniform3f(locs["u_energy"], float(en[0]), float(en[1]), float(en[2]))
            if locs["u_bands"] >= 0:
                bands = st["bands"]
                for i in range(NUM_BANDS):
                    self._bands_arr[i] = float(bands[i]) if i < len(bands) else 0.0
                gl.glUniform1fv(locs["u_bands"], NUM_BANDS, self._bands_arr)

            gl.glBindVertexArray(self._vao)
            gl.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
            gl.glBindVertexArray(0)
            return True

    return GPUCardBackground()
