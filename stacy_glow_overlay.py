#!/usr/bin/env python3
"""
Stacy Screen Edge Glow Overlay
──────────────────────────────
Animated Material 3 wavy edge glow with clockwise rotation.
Fully transparent, click-through overlay using GTK3 + cairo.

Reads Material 3 colors from ~/.config/eww/colors.scss (matugen).
Watches /tmp/stacy_state for state changes.

Drawing: per-edge full gradient x 1-D wave-alpha mask.
Zero segment seams — seamless smooth wave.
Enter: glow depth grows from 0 → full (light floods in from outside
screen edge) with Material 3 expressive overshoot spring.
"""

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk, Gdk, GLib

import cairo
import math
import time
import os
import signal

# ── Config ────────────────────────────────────────────────────────

STATE_FILE  = '/tmp/stacy_state'
COLORS_SCSS = os.path.expanduser('~/.config/eww/colors.scss')

GLOW_DEPTH  = 120          # max px from screen edge
WAVE_COUNT  = 3            # sinusoidal peaks around perimeter
WAVE_AMP    = 0.50         # intensity modulation depth
FPS         = 60
FRAME_MS    = 1000 // FPS
POLL_MS     = 120

# Timing — simple opacity fade (no depth/zoom animation)
ENTER_DUR   = 0.45         # fade in duration
EXIT_DUR    = 0.30         # fade out duration

# ── State Profiles ────────────────────────────────────────────────

PALETTES = {
    'LISTENING':  ['primary',   'secondary', 'tertiary',  'secondary'],
    'SPEAKING':   ['secondary', 'tertiary',  'primary',   'tertiary'],
    'PROCESSING': ['tertiary',  'primary',   'secondary', 'primary'],
    'IDLE':       ['outline',   'outline',   'outline',   'outline'],
}

INTENSITIES = {
    'LISTENING':  1.00,
    'SPEAKING':   0.90,
    'PROCESSING': 1.00,
    'IDLE':       0.45,
}

ROTATION_SPEED = {
    'LISTENING':  0.12,
    'SPEAKING':   0.20,
    'PROCESSING': 0.40,
    'IDLE':       0.05,
}

BREATHE_AMP   = 0.12
BREATHE_SPEED = 1.4

# ── Color Parsing ─────────────────────────────────────────────────

def parse_colors_scss(path):
    colors = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line.startswith('$') and ':' in line and '#' in line:
                    name, _, rest = line.partition(':')
                    name = name.strip().lstrip('$')
                    val = rest.strip().rstrip(';').strip()
                    if val.startswith('#') and len(val) == 7:
                        colors[name] = (
                            int(val[1:3], 16) / 255,
                            int(val[3:5], 16) / 255,
                            int(val[5:7], 16) / 255,
                        )
    except FileNotFoundError:
        pass
    return colors

FALLBACK = {
    'primary':   (1.00, 0.71, 0.60),
    'secondary': (0.91, 0.74, 0.68),
    'tertiary':  (0.83, 0.78, 0.56),
    'outline':   (0.63, 0.55, 0.53),
}

# ── Easing ────────────────────────────────────────────────────────

def ease_out_cubic(t):
    t = max(0.0, min(1.0, t))
    t -= 1.0
    return t * t * t + 1.0

# ── Overlay ───────────────────────────────────────────────────────

class StacyGlowOverlay(Gtk.Window):

    def __init__(self):
        super().__init__(type=Gtk.WindowType.POPUP)

        screen = self.get_screen()
        vis = screen.get_rgba_visual()
        if vis:
            self.set_visual(vis)
        self.set_app_paintable(True)
        self.set_decorated(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(False)
        self.set_can_focus(False)
        self.stick()
        self.set_keep_above(True)
        self.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        self.set_title('stacy-glow-overlay')

        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            self.set_wmclass('stacy-glow', 'StacyGlow')

        display = Gdk.Display.get_default()
        mon = display.get_primary_monitor() or display.get_monitor(0)
        g = mon.get_geometry()
        self.set_default_size(g.width, g.height)
        self.move(g.x, g.y)
        self._w = g.width
        self._h = g.height
        self._perim = 2.0 * (self._w + self._h)

        self.colors = parse_colors_scss(COLORS_SCSS)
        if 'primary' not in self.colors:
            self.colors = FALLBACK

        self.state = 'OFF'
        self.phase = 0.0
        self.anim_t = 0.0
        self.fading_in = False
        self.fading_out = False
        self.target_on = False
        self.vis_flag = False
        self.last_time = time.monotonic()

        self.connect('draw', self._on_draw)
        self.connect('realize', self._on_realize)
        GLib.timeout_add(FRAME_MS, self._tick)
        GLib.timeout_add(POLL_MS, self._poll)

    # ── Click-through ────────────────────────────────────

    def _on_realize(self, w):
        GLib.idle_add(self._passthrough)

    def _passthrough(self):
        win = self.get_window()
        if win:
            win.input_shape_combine_region(cairo.Region(), 0, 0)
        return False

    # ── State poll ───────────────────────────────────────

    def _poll(self):
        try:
            with open(STATE_FILE) as f:
                st = f.read().strip()
        except (FileNotFoundError, IOError):
            st = 'OFF'
        if st != self.state:
            self.state = st
            if st != 'OFF':
                self.target_on = True
                self.fading_in = True
                self.fading_out = False
                if self.anim_t < 0.01:
                    self.anim_t = 0.0
                if not self.vis_flag:
                    self.vis_flag = True
                    self.show_all()
                    GLib.idle_add(self._passthrough)
            else:
                self.target_on = False
                self.fading_out = True
                self.fading_in = False
        return True

    # ── Tick ─────────────────────────────────────────────

    def _tick(self):
        now = time.monotonic()
        dt = now - self.last_time
        self.last_time = now

        if self.fading_in:
            self.anim_t += dt / ENTER_DUR
            if self.anim_t >= 1.0:
                self.anim_t = 1.0
                self.fading_in = False
        elif self.fading_out:
            self.anim_t -= dt / EXIT_DUR
            if self.anim_t <= 0.0:
                self.anim_t = 0.0
                self.fading_out = False
                if self.vis_flag:
                    self.vis_flag = False
                    self.hide()
                return True

        speed = ROTATION_SPEED.get(self.state, 0.08)
        self.phase += dt * speed * 2.0 * math.pi
        if self.phase > 2.0 * math.pi:
            self.phase -= 2.0 * math.pi

        if self.vis_flag:
            self.queue_draw()
        return True

    # ── Wave math ────────────────────────────────────────

    def _perim_t(self, edge, local_t):
        w, h, p = self._w, self._h, self._perim
        if edge == 'top':
            return local_t * w / p
        elif edge == 'right':
            return (w + local_t * h) / p
        elif edge == 'bottom':
            return (w + h + (1.0 - local_t) * w) / p
        else:
            return (2.0 * w + h + (1.0 - local_t) * h) / p

    def _wave_at(self, perim_t, base):
        angle = 2.0 * math.pi * WAVE_COUNT * perim_t - self.phase
        return max(0.0, min(1.0, base * (1.0 + WAVE_AMP * math.sin(angle))))

    # ── Build pixel-perfect 1-px wave masks ──────────────

    def _make_hmask(self, edge, base):
        """W x 1 ARGB32 surface — each pixel's alpha = wave intensity."""
        w = self._w
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, 1)
        stride = surf.get_stride()
        buf = bytearray(stride)
        for x in range(w):
            a = self._wave_at(self._perim_t(edge, (x + 0.5) / w), base)
            v = max(0, min(255, int(a * 255 + 0.5)))
            off = x * 4
            if off + 3 < stride:
                # premultiplied ARGB32: B G R A (little-endian)
                buf[off]   = v
                buf[off+1] = v
                buf[off+2] = v
                buf[off+3] = v
        data = surf.get_data()
        data[:stride] = bytes(buf)
        surf.mark_dirty()
        return surf

    def _make_vmask(self, edge, base):
        """1 x H ARGB32 surface."""
        h = self._h
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, h)
        stride = surf.get_stride()
        total = stride * h
        buf = bytearray(total)
        for y in range(h):
            a = self._wave_at(self._perim_t(edge, (y + 0.5) / h), base)
            v = max(0, min(255, int(a * 255 + 0.5)))
            off = y * stride
            if off + 3 < total:
                buf[off]   = v
                buf[off+1] = v
                buf[off+2] = v
                buf[off+3] = v
        data = surf.get_data()
        data[:total] = bytes(buf)
        surf.mark_dirty()
        return surf

    # ── Draw ─────────────────────────────────────────────

    def _on_draw(self, widget, cr):
        w, h = self._w, self._h
        if w < 1 or h < 1:
            return

        # Clear to fully transparent
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        # Simple opacity fade — depth is always full, glow comes from edges
        if self.fading_in:
            opacity = ease_out_cubic(self.anim_t)
        elif self.fading_out:
            opacity = ease_out_cubic(self.anim_t)
        else:
            opacity = 1.0 if self.target_on else 0.0
        if opacity < 0.005:
            return

        depth = GLOW_DEPTH

        intensity = INTENSITIES.get(self.state, 0.5)
        breathe = 1.0 + BREATHE_AMP * math.sin(
            time.monotonic() * BREATHE_SPEED * 2.0 * math.pi)
        base = opacity * intensity * breathe

        pal = PALETTES.get(self.state, PALETTES['IDLE'])

        self._draw_h(cr, 'top',    depth, pal[0], base)
        self._draw_h(cr, 'bottom', depth, pal[2], base)
        self._draw_v(cr, 'left',   depth, pal[3], base)
        self._draw_v(cr, 'right',  depth, pal[1], base)

    # ── Horizontal edge (top / bottom) ───────────────────

    def _draw_h(self, cr, edge, depth, cname, base):
        r, g, b = self.colors.get(cname, (1, 1, 1))
        w, h = self._w, self._h

        cr.save()

        # Clip + gradient direction
        if edge == 'top':
            cr.rectangle(0, 0, w, depth)
            pat = cairo.LinearGradient(0, 0, 0, depth)
        else:
            cr.rectangle(0, h - depth, w, depth)
            pat = cairo.LinearGradient(0, h, 0, h - depth)

        pat.add_color_stop_rgba(0.0,  r, g, b, 1.00)
        pat.add_color_stop_rgba(0.08, r, g, b, 0.80)
        pat.add_color_stop_rgba(0.25, r, g, b, 0.35)
        pat.add_color_stop_rgba(0.50, r, g, b, 0.08)
        pat.add_color_stop_rgba(0.75, r, g, b, 0.01)
        pat.add_color_stop_rgba(1.0,  r, g, b, 0.0)
        cr.clip()

        # Gradient → group
        cr.push_group()
        cr.set_source(pat)
        cr.paint()
        grad = cr.pop_group()

        # Wave mask (W x 1) → stretched to depth height
        msurf = self._make_hmask(edge, base)
        mpat = cairo.SurfacePattern(msurf)
        mpat.set_filter(cairo.FILTER_BILINEAR)
        m = cairo.Matrix()
        if edge == 'bottom':
            m.translate(0, -(h - depth))
        # Scale 1px height → depth px
        m.scale(1.0, 1.0 / depth)
        mpat.set_matrix(m)
        mpat.set_extend(cairo.Extend.PAD)

        cr.set_source(grad)
        cr.mask(mpat)
        cr.restore()

    # ── Vertical edge (left / right) ─────────────────────

    def _draw_v(self, cr, edge, depth, cname, base):
        r, g, b = self.colors.get(cname, (1, 1, 1))
        w, h = self._w, self._h

        cr.save()

        if edge == 'left':
            cr.rectangle(0, 0, depth, h)
            pat = cairo.LinearGradient(0, 0, depth, 0)
        else:
            cr.rectangle(w - depth, 0, depth, h)
            pat = cairo.LinearGradient(w, 0, w - depth, 0)

        pat.add_color_stop_rgba(0.0,  r, g, b, 1.00)
        pat.add_color_stop_rgba(0.08, r, g, b, 0.75)
        pat.add_color_stop_rgba(0.25, r, g, b, 0.30)
        pat.add_color_stop_rgba(0.50, r, g, b, 0.06)
        pat.add_color_stop_rgba(0.75, r, g, b, 0.01)
        pat.add_color_stop_rgba(1.0,  r, g, b, 0.0)
        cr.clip()

        cr.push_group()
        cr.set_source(pat)
        cr.paint()
        grad = cr.pop_group()

        msurf = self._make_vmask(edge, base)
        mpat = cairo.SurfacePattern(msurf)
        mpat.set_filter(cairo.FILTER_BILINEAR)
        m = cairo.Matrix()
        if edge == 'right':
            m.translate(-(w - depth), 0)
        m.scale(1.0 / depth, 1.0)
        mpat.set_matrix(m)
        mpat.set_extend(cairo.Extend.PAD)

        cr.set_source(grad)
        cr.mask(mpat)
        cr.restore()


# ── Main ──────────────────────────────────────────────────────────

def main():
    signal.signal(signal.SIGTERM, lambda *_: Gtk.main_quit())
    signal.signal(signal.SIGINT, lambda *_: Gtk.main_quit())
    overlay = StacyGlowOverlay()
    overlay.hide()
    Gtk.main()

if __name__ == '__main__':
    main()
