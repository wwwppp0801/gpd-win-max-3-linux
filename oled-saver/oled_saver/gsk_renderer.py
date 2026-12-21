"""GTK4 GSK 场景图渲染后端（GPU 渲染，支持无显示环境构建与节点计数）。

GTK 4.22 的 GL/Vulkan 渲染器会对每帧新建的 GskPath 相关节点（填充/描边）
持续泄漏 tessellation 缓存，165Hz 全屏运行一两分钟后耗尽资源、主循环卡死。
因此实时动画只使用 TextureNode / TextNode / ColorNode 构建。
"""

from __future__ import annotations

import colorsys
import math
from typing import Iterable

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango, PangoCairo  # noqa: E402

from .anim import (
    BarSpec,
    CurveSpec,
    compute_bar_frames,
    compute_comet_frames,
    compute_text_frame,
)
from .config import Config

_TRAIL_STEPS = 40
_TEXT_BASE_PX = 128.0
_TEXT_CACHE_MAX = 8
_DASH_W = 128
_DASH_H = 16
_DOT_SIZE = 128


def _rgba(r: float, g: float, b: float, a: float) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.red = r
    c.green = g
    c.blue = b
    c.alpha = a
    return c


_BLACK = _rgba(0.0, 0.0, 0.0, 1.0)
_ZERO_OFFSET = Graphene.Vec4().init(0.0, 0.0, 0.0, 0.0)


def _tint(r: float, g: float, b: float) -> Graphene.Matrix:
    m = Graphene.Matrix()
    m.init_from_float(
        [
            r,
            0.0,
            0.0,
            0.0,
            0.0,
            g,
            0.0,
            0.0,
            0.0,
            0.0,
            b,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
        ]
    )
    return m


def _texture_from_cairo(surface: cairo.ImageSurface) -> Gdk.Texture:
    surface.flush()
    width = surface.get_width()
    height = surface.get_height()
    raw = GLib.Bytes.new(bytes(surface.get_data()))
    return Gdk.MemoryTexture.new(
        width,
        height,
        Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
        raw,
        surface.get_stride(),
    )


def _make_dot_texture(size: int = _DOT_SIZE) -> Gdk.Texture:
    """白色柔光圆点（预乘 alpha），用于彗核与光晕。"""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    radius = size * 0.5
    grad = cairo.RadialGradient(radius, radius, 0.0, radius, radius, radius)
    grad.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 1.0)
    grad.add_color_stop_rgba(0.22, 1.0, 1.0, 1.0, 0.75)
    grad.add_color_stop_rgba(0.55, 1.0, 1.0, 1.0, 0.22)
    grad.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    cr = cairo.Context(surface)
    cr.set_source(grad)
    cr.paint()
    return _texture_from_cairo(surface)


def _make_dash_texture() -> Gdk.Texture:
    """两端与上下边缘都柔化的短线纹理，用于拼接彗尾。"""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, _DASH_W, _DASH_H)
    cr = cairo.Context(surface)
    for x in range(_DASH_W):
        fx = x / (_DASH_W - 1.0)
        if fx < 0.15:
            ax = fx / 0.15
        elif fx > 0.85:
            ax = (1.0 - fx) / 0.15
        else:
            ax = 1.0
        for y in range(_DASH_H):
            fy = y / (_DASH_H - 1.0)
            ay = math.sin(math.pi * fy)
            a = max(0.0, min(1.0, ax * ay * ay))
            cr.set_source_rgba(1.0, 1.0, 1.0, a)
            cr.rectangle(x, y, 1.0, 1.0)
            cr.fill()
    return _texture_from_cairo(surface)


def _make_text_texture(
    text: str,
) -> tuple[Gdk.Texture, float, float, float, float, float]:
    """用 cairo toy API 把整段文字（含柔光）烘焙成纹理。

    本机缺少 python3-gi-cairo，无法用 PangoCairo 绘制；文字为装饰性 ASCII 时
    toy API 足够，且烘焙后缩放不再涉及字形栅格化。
    """
    probe = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
    pc = cairo.Context(probe)
    pc.select_font_face("DejaVu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    pc.set_font_size(_TEXT_BASE_PX)
    advances = [pc.text_extents(ch).x_advance for ch in text]
    spacing = _TEXT_BASE_PX * 0.22
    base_w = sum(advances) + spacing * max(0, len(text) - 1)
    ascent, descent = pc.font_extents()[:2]
    base_h = ascent + descent
    pad = max(4.0, _TEXT_BASE_PX * 0.16)
    width = int(math.ceil(base_w + pad * 2.0))
    height = int(math.ceil(base_h + pad * 2.0))

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    cr.select_font_face("DejaVu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(_TEXT_BASE_PX)

    def draw_layer(alpha: float, dx: float, dy: float) -> None:
        cr.set_source_rgba(1.0, 1.0, 1.0, alpha)
        x = pad + dx
        baseline = pad + dy + ascent
        for ch, advance in zip(text, advances):
            cr.move_to(x, baseline)
            cr.show_text(ch)
            x += advance + spacing

    offsets = (
        (-1.0, -1.0),
        (1.0, -1.0),
        (-1.0, 1.0),
        (1.0, 1.0),
        (0.0, -1.0),
        (0.0, 1.0),
        (-1.0, 0.0),
        (1.0, 0.0),
    )
    for spread, alpha_mul in ((0.035, 0.10), (0.070, 0.05)):
        radius = max(1.0, _TEXT_BASE_PX * spread)
        for ox, oy in offsets:
            draw_layer(alpha_mul, ox * radius, oy * radius)
    draw_layer(1.0, 0.0, 0.0)

    return (
        _texture_from_cairo(surface),
        float(width),
        float(height),
        pad,
        base_w,
        base_h,
    )


def _make_capsule_texture(width: int, height: int) -> Gdk.Texture:
    """白色胶囊（水平两端渐隐），用于彩条，运行时用颜色矩阵着色。"""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    radius = min(height * 0.5, width * 0.5)
    grad = cairo.LinearGradient(0.0, 0.0, float(width), 0.0)
    grad.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.35)
    grad.add_color_stop_rgba(0.18, 1.0, 1.0, 1.0, 1.0)
    grad.add_color_stop_rgba(0.82, 1.0, 1.0, 1.0, 1.0)
    grad.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.35)
    cr.set_source(grad)
    cr.new_sub_path()
    cr.arc(width - radius, radius, radius, -math.pi * 0.5, math.pi * 0.5)
    cr.arc(radius, radius, radius, math.pi * 0.5, math.pi * 1.5)
    cr.close_path()
    cr.fill()
    return _texture_from_cairo(surface)


class Textures:
    """缓存可以跨帧复用的静态纹理（创建后不再修改）。"""

    def __init__(self) -> None:
        self._dot: Gdk.Texture | None = None
        self._dash: Gdk.Texture | None = None
        self._capsules: dict[tuple[int, int, int], Gdk.Texture] = {}
        self._texts: dict[str, tuple[Gdk.Texture, float, float, float, float, float]] = {}

    def dot(self) -> Gdk.Texture:
        if self._dot is None:
            self._dot = _make_dot_texture()
        return self._dot

    def dash(self) -> Gdk.Texture:
        if self._dash is None:
            self._dash = _make_dash_texture()
        return self._dash

    def capsule(self, index: int, width: float, height: float) -> Gdk.Texture:
        key = (index, int(round(width)), int(round(height)))
        texture = self._capsules.get(key)
        if texture is None:
            if len(self._capsules) > 24:
                self._capsules.clear()
            texture = _make_capsule_texture(max(1, key[1]), max(1, key[2]))
            self._capsules[key] = texture
        return texture

    def text(
        self, text: str
    ) -> tuple[Gdk.Texture, float, float, float, float, float]:
        """把整段文字（含柔光）烘焙成一张纹理，缩放只做纹理采样。"""
        cached = self._texts.get(text)
        if cached is not None:
            return cached

        if len(self._texts) >= 8:
            self._texts.clear()

        entry = _make_text_texture(text)
        self._texts[text] = entry
        return entry


class TextLayoutCache:
    """按文字缓存固定基准字号的 Pango.Layout；缩放交给 GSK 变换完成。

    避免随字号变化反复重新栅格化字形（会造成字库缓存持续增长与视觉跳变）。
    """

    def __init__(self, pango_context: Pango.Context | None = None) -> None:
        self._context = pango_context
        self._cache: dict[str, tuple[Pango.Layout, float, float]] = {}

    def _get_context(self) -> Pango.Context:
        if self._context is None:
            fontmap = PangoCairo.FontMap.get_default()
            self._context = fontmap.create_context()
        return self._context

    def get(self, text: str) -> tuple[Pango.Layout, float, float]:
        cached = self._cache.get(text)
        if cached is not None:
            return cached

        if len(self._cache) >= _TEXT_CACHE_MAX:
            self._cache.pop(next(iter(self._cache)))

        layout = Pango.Layout.new(self._get_context())
        fd = Pango.FontDescription()
        fd.set_family("DejaVu Sans")
        fd.set_weight(Pango.Weight.BOLD)
        fd.set_absolute_size(_TEXT_BASE_PX * Pango.SCALE)
        layout.set_font_description(fd)
        attrs = Pango.AttrList.new()
        attrs.insert(Pango.attr_letter_spacing_new(int(_TEXT_BASE_PX * 0.22 * Pango.SCALE)))
        layout.set_attributes(attrs)
        layout.set_text(text, -1)
        width, height = layout.get_size()
        entry = (layout, width / Pango.SCALE, height / Pango.SCALE)
        self._cache[text] = entry
        return entry


def _append_texture_tinted(
    snapshot: Gtk.Snapshot,
    texture: Gdk.Texture,
    rect: Graphene.Rect,
    r: float,
    g: float,
    b: float,
    alpha: float,
) -> None:
    if alpha <= 0.004:
        return
    snapshot.push_color_matrix(_tint(r, g, b), _ZERO_OFFSET)
    snapshot.push_opacity(min(1.0, alpha))
    snapshot.append_texture(texture, rect)
    snapshot.pop()
    snapshot.pop()


def _append_bars(
    snapshot: Gtk.Snapshot,
    width: int,
    height: int,
    ts: float,
    cfg: Config,
    dim_factor: float,
    bars: Iterable[BarSpec] | None,
    textures: Textures,
) -> None:
    for index, inst in enumerate(
        compute_bar_frames(
            width, height, ts, cfg, alpha_scale=1.0, dim_scale=dim_factor, bars=bars
        )
    ):
        texture = textures.capsule(index, inst.w, inst.h)
        _append_texture_tinted(
            snapshot,
            texture,
            Graphene.Rect().init(inst.x, inst.y, inst.w, inst.h),
            inst.r,
            inst.g,
            inst.b,
            inst.alpha,
        )


def _append_comets(
    snapshot: Gtk.Snapshot,
    width: int,
    height: int,
    ts: float,
    cfg: Config,
    dim_factor: float,
    curves: Iterable[CurveSpec] | None,
    textures: Textures,
) -> None:
    dash = textures.dash()
    dot = textures.dot()
    comets = compute_comet_frames(
        width,
        height,
        ts,
        cfg,
        alpha_scale=1.0,
        dim_scale=dim_factor,
        steps=_TRAIL_STEPS,
        curves=curves,
    )
    for comet in comets:
        for run in comet.runs:
            for (x1, y1, s1), (x2, y2, s2) in zip(run, run[1:]):
                dx = x2 - x1
                dy = y2 - y1
                length = math.hypot(dx, dy)
                if length < 0.5:
                    continue
                s = 0.5 * (s1 + s2)
                alpha = comet.base_alpha * (s**1.7)
                if alpha <= 0.004:
                    continue
                h = (comet.hue - 0.10 * (1.0 - s)) % 1.0
                r, g, b = colorsys.hsv_to_rgb(h, comet.saturation, comet.brightness)
                thickness = max(1.5, comet.line_width * (0.45 + 0.75 * s) * 2.8)
                pad = length * 1.25 * 0.5
                snapshot.push_color_matrix(_tint(r, g, b), _ZERO_OFFSET)
                snapshot.push_opacity(min(1.0, alpha))
                snapshot.save()
                snapshot.translate(
                    Graphene.Point().init(0.5 * (x1 + x2), 0.5 * (y1 + y2))
                )
                snapshot.rotate(math.atan2(dy, dx))
                snapshot.append_texture(
                    dash,
                    Graphene.Rect().init(-pad, -thickness * 0.5, pad * 2.0, thickness),
                )
                snapshot.restore()
                snapshot.pop()
                snapshot.pop()

        head_r, head_g, head_b = comet.head_rgb
        for radius, alpha_mul in (
            (comet.line_width * 8.0, 0.06),
            (comet.line_width * 3.4, 0.18),
        ):
            _append_texture_tinted(
                snapshot,
                dot,
                Graphene.Rect().init(
                    comet.head_x - radius, comet.head_y - radius, radius * 2.0, radius * 2.0
                ),
                head_r,
                head_g,
                head_b,
                comet.base_alpha * alpha_mul,
            )
        core = max(1.4, comet.line_width * 1.5)
        _append_texture_tinted(
            snapshot,
            dot,
            Graphene.Rect().init(
                comet.head_x - core, comet.head_y - core, core * 2.0, core * 2.0
            ),
            1.0,
            1.0,
            1.0,
            comet.base_alpha * 1.2,
        )


def _append_genspark(
    snapshot: Gtk.Snapshot,
    width: int,
    height: int,
    t: float,
    cfg: Config,
    dim_factor: float,
    textures: Textures,
) -> None:
    tf = compute_text_frame(width, height, t, cfg, alpha_scale=1.0, dim_scale=dim_factor)
    if tf is None:
        return
    texture, tex_w, tex_h, pad, base_w, base_h = textures.text(tf.text)
    scale = tf.size / _TEXT_BASE_PX
    text_w = base_w * scale
    text_h = base_h * scale
    half_w = text_w * 0.5 + tf.size * 0.15
    half_h = text_h * 0.5 + tf.size * 0.15
    cx = max(half_w, min(width - half_w, width * tf.cx_ratio))
    cy = max(half_h, min(height - half_h, height * tf.cy_ratio))
    x = cx - text_w * 0.5
    y = cy - text_h * 0.5

    cr, cg, cb = tf.core_rgb
    _append_texture_tinted(
        snapshot,
        texture,
        Graphene.Rect().init(
            x - pad * scale,
            y - pad * scale,
            tex_w * scale,
            tex_h * scale,
        ),
        cr,
        cg,
        cb,
        tf.alpha,
    )


def snapshot_scene(
    snapshot: Gtk.Snapshot,
    width: int,
    height: int,
    t: float,
    cfg: Config,
    opacity: float = 1.0,
    dim_factor: float = 1.0,
    text_cache: TextLayoutCache | None = None,
    textures: Textures | None = None,
    bars: Iterable[BarSpec] | None = None,
    curves: Iterable[CurveSpec] | None = None,
) -> None:
    """将一帧 OLED 动画提交到 Gtk.Snapshot（只用 GPU 友好的纹理/文字节点）。"""
    if width <= 0 or height <= 0:
        return

    bounds = Graphene.Rect().init(0.0, 0.0, float(width), float(height))
    snapshot.append_color(_BLACK, bounds)

    alpha_scale = max(0.0, min(1.0, opacity))
    if alpha_scale <= 0.0:
        return

    pushed_opacity = alpha_scale < 0.999
    if pushed_opacity:
        snapshot.push_opacity(alpha_scale)

    tex = textures if textures is not None else Textures()
    ts = t * cfg.speed
    if cfg.style == "bars":
        _append_bars(snapshot, width, height, ts, cfg, dim_factor, bars, tex)
    else:
        _append_comets(snapshot, width, height, ts, cfg, dim_factor, curves, tex)

    _append_genspark(snapshot, width, height, t, cfg, dim_factor, tex)

    if pushed_opacity:
        snapshot.pop()


def build_scene_node(
    width: int,
    height: int,
    t: float,
    cfg: Config,
    opacity: float = 1.0,
    dim_factor: float = 1.0,
    text_cache: TextLayoutCache | None = None,
    textures: Textures | None = None,
    bars: Iterable[BarSpec] | None = None,
    curves: Iterable[CurveSpec] | None = None,
) -> Gsk.RenderNode | None:
    """离屏构建整帧 GSK 场景图节点树（不依赖显示器，可用于单测与基准）。"""
    snap = Gtk.Snapshot.new()
    snapshot_scene(
        snap,
        width,
        height,
        t,
        cfg,
        opacity=opacity,
        dim_factor=dim_factor,
        text_cache=text_cache,
        textures=textures,
        bars=bars,
        curves=curves,
    )
    return snap.to_node()


def count_render_nodes(node: Gsk.RenderNode | None) -> int:
    """递归统计 Gsk.RenderNode 树中的节点总数。"""
    if node is None:
        return 0
    total = 1
    if hasattr(node, "get_n_children"):
        for i in range(node.get_n_children()):
            total += count_render_nodes(node.get_child(i))
    elif hasattr(node, "get_child"):
        total += count_render_nodes(node.get_child())
    return total
