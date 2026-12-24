"""OpenGL ES 3.0 渲染器：几何与着色全部在 GPU 上完成，每帧只有几次 draw call。

通过 ctypes 直接调用 Mesa 的 libGLESv2 / libEGL，不需要 PyOpenGL。
窗口（Gtk.GLArea）与离屏单帧（EGL surfaceless）共用同一份代码。
"""

from __future__ import annotations

import ctypes as C
import functools
import math
from pathlib import Path

import cairo

from .anim import DUST_LIFE, MAX_SHAPES, BarField, CometField, compute_text_frame
from .config import Config

_SEGMENTS = 96
_DUST_PER_COMET = 44
_TEXT_PX = 160

_GL_TRIANGLES = 0x0004
_GL_TRIANGLE_STRIP = 0x0005
_GL_ONE = 1
_GL_BLEND = 0x0BE2
_GL_DEPTH_TEST = 0x0B71
_GL_SCISSOR_TEST = 0x0C11
_GL_COLOR_BUFFER_BIT = 0x4000
_GL_TEXTURE_2D = 0x0DE1
_GL_TEXTURE0 = 0x84C0
_GL_RGBA = 0x1908
_GL_RGBA8 = 0x8058
_GL_UNSIGNED_BYTE = 0x1401
_GL_LINEAR = 0x2601
_GL_LINEAR_MIPMAP_LINEAR = 0x2703
_GL_CLAMP_TO_EDGE = 0x812F
_GL_FRAMEBUFFER = 0x8D40
_GL_COLOR_ATTACHMENT0 = 0x8CE0
_GL_FRAMEBUFFER_COMPLETE = 0x8CD5
_GL_FRAGMENT_SHADER = 0x8B30
_GL_VERTEX_SHADER = 0x8B31

_u, _i, _f, _p = C.c_uint, C.c_int, C.c_float, C.c_void_p
_GL_API: dict[str, tuple] = {
    "glActiveTexture": (None, _u),
    "glAttachShader": (None, _u, _u),
    "glBindFramebuffer": (None, _u, _u),
    "glBindTexture": (None, _u, _u),
    "glBindVertexArray": (None, _u),
    "glBlendFunc": (None, _u, _u),
    "glCheckFramebufferStatus": (_u, _u),
    "glClear": (None, _u),
    "glClearColor": (None, _f, _f, _f, _f),
    "glCompileShader": (None, _u),
    "glCreateProgram": (_u,),
    "glCreateShader": (_u, _u),
    "glDeleteProgram": (None, _u),
    "glDeleteShader": (None, _u),
    "glDeleteTextures": (None, _i, _p),
    "glDeleteVertexArrays": (None, _i, _p),
    "glDisable": (None, _u),
    "glDrawArrays": (None, _u, _i, _i),
    "glDrawArraysInstanced": (None, _u, _i, _i, _i),
    "glEnable": (None, _u),
    "glFramebufferTexture2D": (None, _u, _u, _u, _u, _i),
    "glGenFramebuffers": (None, _i, _p),
    "glGenTextures": (None, _i, _p),
    "glGenVertexArrays": (None, _i, _p),
    "glGenerateMipmap": (None, _u),
    "glGetError": (_u,),
    "glGetProgramInfoLog": (None, _u, _i, _p, _p),
    "glGetProgramiv": (None, _u, _u, _p),
    "glGetShaderInfoLog": (None, _u, _i, _p, _p),
    "glGetShaderiv": (None, _u, _u, _p),
    "glGetUniformLocation": (_i, _u, C.c_char_p),
    "glLinkProgram": (None, _u),
    "glReadPixels": (None, _i, _i, _i, _i, _u, _u, _p),
    "glShaderSource": (None, _u, _i, _p, _p),
    "glTexImage2D": (None, _u, _i, _i, _i, _i, _i, _u, _u, _p),
    "glTexParameteri": (None, _u, _u, _i),
    "glUniform1f": (None, _i, _f),
    "glUniform1fv": (None, _i, _i, _p),
    "glUniform2f": (None, _i, _f, _f),
    "glUniform3f": (None, _i, _f, _f, _f),
    "glUniform4f": (None, _i, _f, _f, _f, _f),
    "glUniform4fv": (None, _i, _i, _p),
    "glUseProgram": (None, _u),
    "glViewport": (None, _i, _i, _i, _i),
}


class GLError(RuntimeError):
    """OpenGL 初始化失败。"""


class _Api:
    pass


@functools.cache
def _load_gl() -> _Api:
    try:
        lib = C.CDLL("libGLESv2.so.2")
    except OSError as exc:
        raise GLError(f"无法加载 libGLESv2.so.2: {exc}") from exc
    api = _Api()
    for name, (restype, *argtypes) in _GL_API.items():
        func = getattr(lib, name)
        func.restype = restype
        func.argtypes = argtypes
        setattr(api, name, func)
    return api


_HEADER = """#version 300 es
precision highp float;
precision highp int;
"""

# 输出前统一处理：亮度 × 淡入淡出，低于半个灰阶的光晕直接归零（像素真正熄灭），
# 其余加三角噪声抖动，消除 8bit 暗部渐变在 OLED 上的色阶断带。
_FRAG_COMMON = """
uniform float uGain;
out vec4 fragColor;

float hash12(vec2 p) {
    vec3 q = fract(vec3(p.xyx) * 0.1031);
    q += dot(q, q.yzx + 33.33);
    return fract((q.x + q.y) * q.z);
}

void emit(vec3 c) {
    c = c * uGain * 255.0 - 0.6;
    if (max(c.r, max(c.g, c.b)) <= 0.0) discard;
    float n = hash12(gl_FragCoord.xy) - 0.5;
    fragColor = vec4(max(c + n * 0.9, 0.0) / 255.0, 0.0);
}

vec3 hue2rgb(float h, float s) {
    vec3 k = clamp(abs(fract(h + vec3(0.0, 2.0, 1.0) / 3.0) * 6.0 - 3.0) - 1.0, 0.0, 1.0);
    k = k * k * (3.0 - 2.0 * k);
    return mix(vec3(1.0), k, s);
}
"""

_COMET_COMMON = f"""
uniform vec2 uSize;
uniform vec4 uComet[{MAX_SHAPES * 4}];
uniform float uTau[{MAX_SHAPES}];

// 返回 (y, dy/dx)，x 与 y 均为屏幕归一化坐标
vec2 path(int c, float x, float tau) {{
    vec4 a = uComet[c * 4];
    vec4 b = uComet[c * 4 + 1];
    float p1 = a.z * x + b.x + a.w * tau;
    float p2 = b.z * x + uComet[c * 4 + 2].x + b.w * tau;
    return vec2(a.x + a.y * sin(p1) + b.y * sin(p2),
                a.y * a.z * cos(p1) + b.y * b.z * cos(p2));
}}

vec4 toClip(vec2 px) {{
    return vec4(px.x / uSize.x * 2.0 - 1.0, 1.0 - px.y / uSize.y * 2.0, 0.0, 1.0);
}}
"""

_COMET_VERT = _COMET_COMMON + f"""
out vec2 vPos;            // x: 到彗头的弧长（像素，向尾为正）, y: 到中心线的距离
flat out vec4 vShape;     // 彗核半径, 尾长, 色相, 饱和度
flat out float vAlpha;

void main() {{
    int c = gl_InstanceID;
    vec4 p2 = uComet[c * 4 + 2];
    vec4 p3 = uComet[c * 4 + 3];
    float radius = max(p2.w * uSize.y, 0.9);
    float halo = radius * 13.0;
    float tailPx = p2.z * uSize.x;

    // s: 0 在彗头前方，1 在尾端；彗头附近采样更密
    float s = float(gl_VertexID / 2) / {_SEGMENTS}.0;
    float back = mix(-halo, tailPx, s * s * 0.45 + s * 0.55);
    float head = p3.w * uTau[c] - 0.03;
    float u = head - back / uSize.x;
    float x = p2.y > 0.0 ? u : 1.0 - u;

    vec2 yd = path(c, x, uTau[c]);
    vec2 tangent = vec2(uSize.x, yd.y * uSize.y);
    float len = length(tangent);
    vec2 normal = vec2(-tangent.y, tangent.x) / len;
    float along = clamp(back / tailPx, 0.0, 1.0);
    float side = float(gl_VertexID & 1) * 2.0 - 1.0;
    float width = halo * mix(1.0, 0.30, sqrt(along));

    gl_Position = toClip(vec2(x * uSize.x, yd.x * uSize.y) + normal * side * width);
    vPos = vec2(back * len / uSize.x, side * width);
    vShape = vec4(radius, tailPx, p3.x, p3.y);
    vAlpha = p3.z * (0.80 + 0.20 * sin(uTau[c] * 0.8 + p2.x));
}}
"""

_COMET_FRAG = _FRAG_COMMON + """
in vec2 vPos;
flat in vec4 vShape;
flat in float vAlpha;

void main() {
    float radius = vShape.x;
    float ahead = min(vPos.x, 0.0);
    float along = clamp(vPos.x / vShape.y, 0.0, 1.0);
    float fade = 1.0 - along;
    float body = fade * fade * (0.35 + 0.65 * fade);

    float r2 = (vPos.y * vPos.y + ahead * ahead) / (radius * radius);
    float taper = mix(1.0, 0.42, along);
    float core = exp(-r2 / (taper * taper));
    float halo = 0.17 * exp(-r2 / (14.0 * taper * taper));
    float head2 = dot(vPos, vPos) / (radius * radius);
    float bloom = 0.85 * exp(-head2 / 3.2) + 0.20 * exp(-head2 / 26.0);

    vec3 tint = hue2rgb(vShape.z - 0.15 * along, vShape.w);
    float heat = exp(-max(vPos.x, 0.0) / (radius * 34.0));
    vec3 hot = mix(tint, vec3(1.0), 0.78 * heat);
    emit((hot * core * body + tint * halo * body + mix(tint, vec3(1.0), 0.55) * bloom) * vAlpha);
}
"""

_DUST_VERT = _COMET_COMMON + f"""
out vec2 vUv;
flat out vec4 vColor;     // 色相, 饱和度, 亮度

float hash(float n) {{ return fract(sin(n * 12.9898) * 43758.5453); }}

void main() {{
    int c = gl_InstanceID / {_DUST_PER_COMET};
    int j = gl_InstanceID % {_DUST_PER_COMET};
    vec4 p2 = uComet[c * 4 + 2];
    vec4 p3 = uComet[c * 4 + 3];
    float id = float(j) + 61.0 * p2.x;
    float r1 = hash(id + 1.7), r2 = hash(id + 9.1), r3 = hash(id + 23.3);

    // 彗头经过 birth 时诞生一粒星尘，留在原地缓慢飘散后熄灭
    float birth = (float(j) + r1) / {_DUST_PER_COMET}.0;
    float age = uTau[c] - (birth + 0.03) / p3.w;
    float life = {DUST_LIFE} * (0.45 + 0.55 * r2);
    float k = age / life;
    if (k <= 0.0 || k >= 1.0) {{
        gl_Position = vec4(2.0, 2.0, 0.0, 1.0);
        vUv = vec2(0.0);
        vColor = vec4(0.0);
        return;
    }}
    float x = p2.y > 0.0 ? birth : 1.0 - birth;
    float y = path(c, x, uTau[c] - age).x;
    float spread = (r3 - 0.5) * 2.0;
    vec2 center = vec2(x * uSize.x, y * uSize.y)
        + uSize.y * vec2(p2.y * 0.010 * k, spread * 0.026 * sqrt(k) + 0.006 * k * k);
    vec2 corner = vec2(float(gl_VertexID & 1), float(gl_VertexID >> 1)) * 2.0 - 1.0;
    float size = uSize.y * 0.0032 * (0.6 + 0.7 * r1);
    gl_Position = toClip(center + corner * size);
    vUv = corner;
    float twinkle = 0.62 + 0.38 * sin(age * (7.0 + 6.0 * r2) + r3 * 6.28);
    float glow = smoothstep(0.0, 0.08, k) * (1.0 - k) * (1.0 - k);
    vColor = vec4(p3.x - 0.10 * k, p3.y * 0.75, 0.62 * p3.z * glow * twinkle, 0.0);
}}
"""

_DUST_FRAG = _FRAG_COMMON + """
in vec2 vUv;
flat in vec4 vColor;

void main() {
    emit(hue2rgb(vColor.x, vColor.y) * vColor.z * exp(-dot(vUv, vUv) * 5.5));
}
"""

_BAR_VERT = f"""
uniform vec2 uSize;
uniform vec4 uBar[{MAX_SHAPES * 2}];
out vec2 vPos;
flat out vec2 vHalf;
flat out vec4 vColor;

void main() {{
    vec4 rect = uBar[gl_InstanceID * 2] * uSize.xyxy;
    vec2 corner = vec2(float(gl_VertexID & 1), float(gl_VertexID >> 1)) * 2.0 - 1.0;
    vHalf = rect.zw * 0.5;
    vPos = corner * (vHalf + rect.w);
    vec2 px = rect.xy + vHalf + vPos;
    gl_Position = vec4(px.x / uSize.x * 2.0 - 1.0, 1.0 - px.y / uSize.y * 2.0, 0.0, 1.0);
    vColor = uBar[gl_InstanceID * 2 + 1];
}}
"""

_BAR_FRAG = _FRAG_COMMON + """
in vec2 vPos;
flat in vec2 vHalf;
flat in vec4 vColor;

void main() {
    float r = vHalf.y;
    float d = length(vec2(max(abs(vPos.x) - (vHalf.x - r), 0.0), vPos.y)) - r;
    float fill = 1.0 - smoothstep(-0.75, 0.75, d);
    float halo = 0.16 * exp(-max(d, 0.0) / (r * 0.20)) * (1.0 - fill);
    float ends = mix(0.12, 1.0, smoothstep(1.0, 0.45, abs(vPos.x) / vHalf.x));
    float sheen = 0.78 + 0.22 * (1.0 - clamp(abs(vPos.y + r * 0.25) / r, 0.0, 1.0));
    emit(vColor.rgb * vColor.a * ends * (fill * sheen + halo));
}
"""

_TEXT_VERT = """
uniform vec2 uSize;
uniform vec4 uRect;
out vec2 vUv;

void main() {
    vUv = vec2(float(gl_VertexID & 1), float(gl_VertexID >> 1));
    vec2 px = uRect.xy + vUv * uRect.zw;
    gl_Position = vec4(px.x / uSize.x * 2.0 - 1.0, 1.0 - px.y / uSize.y * 2.0, 0.0, 1.0);
}
"""

# 纹理 R 通道为字形，G 通道为柔光
_TEXT_FRAG = _FRAG_COMMON + """
uniform sampler2D uTex;
uniform vec3 uText;       // 亮度, 流光位置, 色调
in vec2 vUv;

void main() {
    vec2 t = texture(uTex, vUv).rg;
    if (t.r + t.g < 0.004) discard;
    vec3 ice = vec3(0.70, 0.88, 1.00);
    vec3 violet = vec3(0.84, 0.78, 1.00);
    vec3 tint = mix(ice, violet, clamp(uText.z + (vUv.x - 0.5) * 0.7, 0.0, 1.0));
    float d = (vUv.x + (vUv.y - 0.5) * 0.10 - uText.y) / 0.13;
    float sweep = exp(-d * d);
    vec3 face = mix(tint, vec3(1.0), sweep) * t.r;
    emit((face * (1.0 + 0.25 * sweep) + tint * t.g * (0.20 + 0.35 * sweep)) * uText.x);
}
"""


def _bake_text(text: str) -> tuple[bytes, int, int, float, float]:
    """把文字与柔光烘焙成一张 RGBA 纹理，返回 (数据, 宽, 高, 文字宽, 文字高)。"""

    def setup(cr: cairo.Context) -> None:
        cr.select_font_face("Ubuntu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(_TEXT_PX)

    probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 8, 8))
    setup(probe)
    spacing = _TEXT_PX * 0.26
    advances = [probe.text_extents(ch).x_advance for ch in text]
    ascent, descent = probe.font_extents()[:2]
    text_w = sum(advances) + spacing * (len(text) - 1)
    text_h = ascent + descent
    pad = _TEXT_PX * 0.30
    # 超长文字等比缩小，保证不超过 GLES 3.0 规范保证的最小纹理上限
    fit = min(1.0, 2048.0 / (text_w + 2 * pad))
    width = max(1, math.ceil((text_w + 2 * pad) * fit))
    height = max(1, math.ceil((text_h + 2 * pad) * fit))

    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    cr = cairo.Context(surface)
    cr.scale(fit, fit)
    setup(cr)
    x = pad
    for ch, advance in zip(text, advances):
        cr.move_to(x, pad + ascent)
        cr.text_path(ch)
        x += advance + spacing
    path = cr.copy_path()
    cr.set_operator(cairo.OPERATOR_ADD)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    # 由宽到窄叠加描边，近似高斯柔光
    layers = 28
    for i in range(layers):
        spread = 1.0 - i / layers
        cr.new_path()
        cr.append_path(path)
        cr.set_line_width(2 * pad * 0.95 * spread)
        cr.set_source_rgb(0.0, 1.9 * (1.0 - spread) ** 1.6 / layers + 0.004, 0.0)
        cr.stroke()
    cr.new_path()
    cr.append_path(path)
    cr.set_source_rgb(1.0, 0.0, 0.0)
    cr.fill()
    surface.flush()

    bgrx = surface.get_data()
    rgba = bytearray(b"\xff" * len(bgrx))
    rgba[0::4] = bgrx[2::4]
    rgba[1::4] = bgrx[1::4]
    return bytes(rgba), width, height, text_w, text_h


class _Program:
    def __init__(self, gl: _Api, vert: str, frag: str) -> None:
        self._gl = gl
        self.id = gl.glCreateProgram()
        for kind, source in ((_GL_VERTEX_SHADER, vert), (_GL_FRAGMENT_SHADER, frag)):
            shader = gl.glCreateShader(kind)
            text = C.c_char_p((_HEADER + source).encode())
            gl.glShaderSource(shader, 1, C.byref(text), None)
            gl.glCompileShader(shader)
            self._check(gl.glGetShaderiv, gl.glGetShaderInfoLog, shader, 0x8B81)
            gl.glAttachShader(self.id, shader)
            gl.glDeleteShader(shader)
        gl.glLinkProgram(self.id)
        self._check(gl.glGetProgramiv, gl.glGetProgramInfoLog, self.id, 0x8B82)

    @staticmethod
    def _check(get_iv, get_log, obj: int, status: int) -> None:
        ok = C.c_int()
        get_iv(obj, status, C.byref(ok))
        if not ok.value:
            log = C.create_string_buffer(4096)
            get_log(obj, len(log), None, log)
            raise GLError(f"着色器编译/链接失败: {log.value.decode(errors='replace')}")

    def loc(self, name: str) -> int:
        return self._gl.glGetUniformLocation(self.id, name.encode())


class SceneRenderer:
    """在当前 GLES 上下文中绘制场景；所有 GL 资源只在构造时创建一次。"""

    def __init__(self, cfg: Config) -> None:
        self._gl = gl = _load_gl()
        self._cfg = cfg
        self._programs: list[_Program] = []
        self._size = (0, 0)
        self._textures = (C.c_uint * 1)()
        self._vao = (C.c_uint * 1)()
        gl.glGenVertexArrays(1, self._vao)

        self._comets = CometField(cfg) if cfg.style != "bars" else None
        self._bars = BarField(cfg) if cfg.style == "bars" else None
        if self._comets is not None:
            self._comet = self._program(_COMET_VERT, _COMET_FRAG)
            self._dust = self._program(_DUST_VERT, _DUST_FRAG)
            self._comet_programs = [
                (p.id, p.loc("uGain"), p.loc("uComet"), p.loc("uTau"))
                for p in (self._comet, self._dust)
            ]
            self._comet_ptr = C.c_void_p(self._comets.params.buffer_info()[0])
            self._tau_ptr = C.c_void_p(self._comets.tau.buffer_info()[0])
        if self._bars is not None:
            self._bar = self._program(_BAR_VERT, _BAR_FRAG)
            self._bar_locs = (self._bar.loc("uGain"), self._bar.loc("uBar"))
        self._has_text = bool(cfg.text) and cfg.text_alpha > 0.0
        if self._has_text:
            self._text = self._program(_TEXT_VERT, _TEXT_FRAG)
            self._text_locs = tuple(self._text.loc(n) for n in ("uGain", "uRect", "uText"))
            self._upload_text(cfg.text)
        error = gl.glGetError()
        if error:
            raise GLError(f"OpenGL 初始化错误 0x{error:04x}")

    def _program(self, vert: str, frag: str) -> _Program:
        program = _Program(self._gl, vert, frag)
        self._programs.append(program)
        return program

    def _upload_text(self, text: str) -> None:
        gl = self._gl
        data, width, height, self._text_w, self._text_h = _bake_text(text)
        gl.glGenTextures(1, self._textures)
        gl.glActiveTexture(_GL_TEXTURE0)
        gl.glBindTexture(_GL_TEXTURE_2D, self._textures[0])
        gl.glTexImage2D(
            _GL_TEXTURE_2D, 0, _GL_RGBA8, width, height, 0, _GL_RGBA, _GL_UNSIGNED_BYTE, data
        )
        gl.glGenerateMipmap(_GL_TEXTURE_2D)
        for name, value in (
            (0x2801, _GL_LINEAR_MIPMAP_LINEAR),
            (0x2800, _GL_LINEAR),
            (0x2802, _GL_CLAMP_TO_EDGE),
            (0x2803, _GL_CLAMP_TO_EDGE),
        ):
            gl.glTexParameteri(_GL_TEXTURE_2D, name, value)

    def _resize(self, width: int, height: int) -> None:
        self._size = (width, height)
        for program in self._programs:
            self._gl.glUseProgram(program.id)
            self._gl.glUniform2f(program.loc("uSize"), width, height)

    def render(self, width: int, height: int, t: float, opacity: float, dim: float) -> None:
        """绘制 t 秒时的画面到当前绑定的帧缓冲。"""
        gl = self._gl
        gl.glViewport(0, 0, width, height)
        gl.glDisable(_GL_SCISSOR_TEST)
        gl.glClearColor(0.0, 0.0, 0.0, 1.0)
        gl.glClear(_GL_COLOR_BUFFER_BIT)
        gain = opacity * dim
        if gain <= 0.0 or width <= 0 or height <= 0:
            return
        if (width, height) != self._size:
            self._resize(width, height)

        gl.glDisable(_GL_DEPTH_TEST)
        gl.glEnable(_GL_BLEND)
        gl.glBlendFunc(_GL_ONE, _GL_ONE)
        gl.glBindVertexArray(self._vao[0])
        cfg = self._cfg
        ts = t * cfg.speed
        shape_gain = gain * cfg.brightness * 1.15

        if self._comets is not None:
            field = self._comets
            field.update(ts)
            n = field.count
            for index, (program, gain_loc, comet_loc, tau_loc) in enumerate(self._comet_programs):
                gl.glUseProgram(program)
                gl.glUniform1f(gain_loc, shape_gain)
                gl.glUniform1fv(tau_loc, n, self._tau_ptr)
                if field.dirty:
                    gl.glUniform4fv(comet_loc, n * 4, self._comet_ptr)
                if index == 0:
                    gl.glDrawArraysInstanced(_GL_TRIANGLE_STRIP, 0, (_SEGMENTS + 1) * 2, n)
                else:
                    gl.glDrawArraysInstanced(_GL_TRIANGLE_STRIP, 0, 4, n * _DUST_PER_COMET)
            field.dirty = False
        elif self._bars is not None:
            self._bars.update(ts)
            gl.glUseProgram(self._bar.id)
            gl.glUniform1f(self._bar_locs[0], shape_gain)
            gl.glUniform4fv(
                self._bar_locs[1], self._bars.count * 2, self._bars.params.buffer_info()[0]
            )
            gl.glDrawArraysInstanced(_GL_TRIANGLE_STRIP, 0, 4, self._bars.count)

        if self._has_text:
            self._render_text(width, height, t, gain)
        gl.glDisable(_GL_BLEND)
        gl.glBindVertexArray(0)
        gl.glUseProgram(0)

    def _render_text(self, width: int, height: int, t: float, gain: float) -> None:
        frame = compute_text_frame(t, self._cfg)
        if frame is None:
            return
        gl = self._gl
        pad = _TEXT_PX * 0.30
        scale = self._cfg.text_size * height * frame.scale / _TEXT_PX
        # 过长的文字按屏宽收缩，始终完整留在屏幕内
        scale = min(scale, 0.96 * width / (self._text_w + 2 * pad))
        half_w = (self._text_w * 0.5 + pad) * scale
        half_h = (self._text_h * 0.5 + pad) * scale
        cx = max(half_w, min(width - half_w, width * frame.cx))
        cy = max(half_h, min(height - half_h, height * frame.cy))
        gain_loc, rect_loc, text_loc = self._text_locs
        gl.glUseProgram(self._text.id)
        gl.glActiveTexture(_GL_TEXTURE0)
        gl.glBindTexture(_GL_TEXTURE_2D, self._textures[0])
        gl.glUniform1f(gain_loc, gain)
        gl.glUniform4f(rect_loc, cx - half_w, cy - half_h, 2 * half_w, 2 * half_h)
        gl.glUniform3f(text_loc, frame.alpha, frame.sweep, frame.tint)
        gl.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
        gl.glBindTexture(_GL_TEXTURE_2D, 0)

    def close(self) -> None:
        """释放 GL 资源（需要上下文仍为当前）。"""
        for program in self._programs:
            self._gl.glDeleteProgram(program.id)
        self._programs.clear()
        self._gl.glDeleteTextures(1, self._textures)
        self._gl.glDeleteVertexArrays(1, self._vao)


class OffscreenContext:
    """EGL surfaceless 离屏上下文，用于导出单帧与像素级测试，不需要显示器。"""

    def __init__(self, width: int, height: int) -> None:
        try:
            self._egl = egl = C.CDLL("libEGL.so.1")
        except OSError as exc:
            raise GLError(f"无法加载 libEGL.so.1: {exc}") from exc
        for name, restype, *argtypes in (
            ("eglGetPlatformDisplay", _p, _u, _p, _p),
            ("eglInitialize", _u, _p, _p, _p),
            ("eglBindAPI", _u, _u),
            ("eglChooseConfig", _u, _p, _p, _p, _i, _p),
            ("eglCreateContext", _p, _p, _p, _p, _p),
            ("eglMakeCurrent", _u, _p, _p, _p, _p),
            ("eglDestroyContext", _u, _p, _p),
            ("eglTerminate", _u, _p),
        ):
            func = getattr(egl, name)
            func.restype = restype
            func.argtypes = argtypes
        self.width, self.height = width, height
        self._context = None
        self._display = egl.eglGetPlatformDisplay(0x31DD, None, None)
        if not self._display or not egl.eglInitialize(self._display, None, None):
            raise GLError("EGL surfaceless 平台不可用")
        config, count = C.c_void_p(), C.c_int()
        attrs = (_i * 5)(0x3040, 0x40, 0x3033, 0, 0x3038)  # ES3 可渲染，不要求 surface
        egl.eglBindAPI(0x30A0)
        egl.eglChooseConfig(self._display, attrs, C.byref(config), 1, C.byref(count))
        if count.value < 1:
            raise GLError("没有支持 OpenGL ES 3 的 EGL 配置")
        self._context = egl.eglCreateContext(
            self._display, config, None, (_i * 3)(0x3098, 3, 0x3038)
        )
        if not self._context or not egl.eglMakeCurrent(self._display, None, None, self._context):
            raise GLError("无法创建 OpenGL ES 3 上下文")
        gl = self._gl = _load_gl()
        texture, fbo = (_u * 1)(), (_u * 1)()
        gl.glGenTextures(1, texture)
        gl.glBindTexture(_GL_TEXTURE_2D, texture[0])
        gl.glTexImage2D(
            _GL_TEXTURE_2D, 0, _GL_RGBA8, width, height, 0, _GL_RGBA, _GL_UNSIGNED_BYTE, None
        )
        gl.glGenFramebuffers(1, fbo)
        gl.glBindFramebuffer(_GL_FRAMEBUFFER, fbo[0])
        gl.glFramebufferTexture2D(
            _GL_FRAMEBUFFER, _GL_COLOR_ATTACHMENT0, _GL_TEXTURE_2D, texture[0], 0
        )
        if gl.glCheckFramebufferStatus(_GL_FRAMEBUFFER) != _GL_FRAMEBUFFER_COMPLETE:
            raise GLError("离屏帧缓冲不完整")

    def read_rgba(self) -> bytearray:
        """读回像素（自下而上的 RGBA）。"""
        data = bytearray(self.width * self.height * 4)
        view = (C.c_char * len(data)).from_buffer(data)
        self._gl.glReadPixels(
            0, 0, self.width, self.height, _GL_RGBA, _GL_UNSIGNED_BYTE, C.addressof(view)
        )
        return data

    def close(self) -> None:
        if self._context:
            self._egl.eglMakeCurrent(self._display, None, None, None)
            self._egl.eglDestroyContext(self._display, self._context)
            self._context = None


def render_frame_png(
    output_path: str | Path, width: int, height: int, t: float, cfg: Config, opacity: float = 1.0
) -> Path:
    """用与窗口相同的着色器离屏渲染单帧并保存为 PNG。"""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    context = OffscreenContext(width, height)
    try:
        renderer = SceneRenderer(cfg)
        renderer.render(width, height, t, opacity, 1.0)
        rgba = context.read_rgba()
        renderer.close()
    finally:
        context.close()
    stride = width * 4
    flipped = bytearray(len(rgba))
    for y in range(height):
        flipped[y * stride:(y + 1) * stride] = rgba[(height - 1 - y) * stride:(height - y) * stride]
    bgrx = bytearray(flipped)
    bgrx[0::4], bgrx[2::4] = flipped[2::4], flipped[0::4]
    cairo.ImageSurface.create_for_data(
        bgrx, cairo.FORMAT_RGB24, width, height, stride
    ).write_to_png(str(out))
    return out
