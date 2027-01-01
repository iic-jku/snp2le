# SPDX-FileCopyrightText: 2026 Simon Dorrer
# SPDX-License-Identifier: Apache-2.0
"""top_bar.py - control strip.

Dark title bar: title + version, then (right) the two-segment View switch
(Design & Schematic | Plot) + Help.
Light controls row: Load .sNp, Mode (Universal / Structure), Structure, Max
order, Fixed order, Enforce passivity, Passivity ceiling, Thermal noise, Fit range (GHz).
Structures that do not match the loaded port count are greyed out so an invalid choice can
never be made, and the passivity ceiling is greyed out (pinned to its strict default) while
passivity is not enforced.
"""
from __future__ import annotations
import math
from PySide6 import QtCore, QtGui, QtWidgets

from snp2le import __version__
from snp2le.core.structures import default_structure, get_structure, structure_items
from snp2le.core.structures.inductor_fit import (DEFAULT_PEAK_Q_WEIGHT,
                                                 DEFAULT_SHUNT_ACCURACY, PEAK_Q_LEVEL)
from snp2le.core import xschem
from snp2le.core.units import parse_eng, format_eng
from snp2le.core.universal import (PASSIVITY_CEILING_DEFAULT, PASSIVITY_CEILING_MAX,
                                   PASSIVITY_CEILING_MIN, clamp_passivity_ceiling)
from .style import JKU_BLUE, JKU_GRAY, JKU_GREEN, JKU_RED, PANEL_BORDER, DISABLED_FG
from .widgets import FitComboBox, SegmentedSwitch

_DISABLED_GREY = QtGui.QColor(DISABLED_FG)     # greyed-out dropdown items
# Smallest gap between neighbouring controls.  A wider window spreads its spare width over
# every gap (TopBar._fill_gaps), so these set only the narrowest bar, which has to fit a
# maximized window on a 1920 px screen: 1914 px under WSLg, where a wider bar makes Wayland
# abort the app.  The bar needs 1808 px in the IIC-OSIC-TOOLS container (Sans Serif 9).
_GAP = 12
_DIVIDER_PAD = 8           # added to the gap on each side of the divider
_DIVIDER_SHARE = 2         # the divider's gaps take this many shares of the spare width


def _filler():
    """A gap's share of the spare width.  Its minimum is 0 whatever width it is given, so a
    wide window never raises the floor the window can shrink back to."""
    return QtWidgets.QSpacerItem(0, 0, QtWidgets.QSizePolicy.Preferred,
                                 QtWidgets.QSizePolicy.Minimum)


def _reset_icon(color=JKU_BLUE):
    """A circular-arrow 'reset' QIcon: a near-closed ring with a clear arrowhead."""
    pm = QtGui.QPixmap(32, 32); pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm); p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    col = QtGui.QColor(color)
    cx, cy, r = 16, 16, 9.0
    pen = QtGui.QPen(col, 2.6); pen.setCapStyle(QtCore.Qt.RoundCap)
    p.setPen(pen)
    start_deg, span_deg = 120, 305       # near-closed ring, small gap at the top
    p.drawArc(QtCore.QRectF(cx - r, cy - r, 2 * r, 2 * r),
              int(start_deg * 16), int(span_deg * 16))
    # arrowhead at the arc end, oriented along the (counter-clockwise) tangent
    end = math.radians(start_deg + span_deg)
    ex, ey = cx + r * math.cos(end), cy - r * math.sin(end)
    tx, ty = -math.sin(end), -math.cos(end)     # unit tangent (direction of travel)
    nx, ny = math.cos(end), -math.sin(end)      # unit radial (arrow half-width)
    half_len, half_w = 3.25, 4.2
    tip = (ex + tx * half_len, ey + ty * half_len)
    base = (ex - tx * half_len, ey - ty * half_len)
    p.setPen(QtCore.Qt.NoPen); p.setBrush(col)
    path = QtGui.QPainterPath()
    path.moveTo(*tip)
    path.lineTo(base[0] + nx * half_w, base[1] + ny * half_w)
    path.lineTo(base[0] - nx * half_w, base[1] - ny * half_w)
    path.closeSubpath()
    p.drawPath(path)
    p.end()
    return QtGui.QIcon(pm)


def _load_icon(color="#ffffff"):
    """A simple folder QIcon, drawn (not an emoji) so it renders on every platform
    including the Linux container where the emoji glyph is missing."""
    pm = QtGui.QPixmap(32, 32); pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm); p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    p.setPen(QtCore.Qt.NoPen); p.setBrush(QtGui.QColor(color))
    p.drawRoundedRect(QtCore.QRectF(6, 9.5, 9, 5), 1.5, 1.5)       # tab
    p.drawRoundedRect(QtCore.QRectF(6, 12, 20, 12.5), 2.0, 2.0)    # body
    p.end()
    return QtGui.QIcon(pm)


def _state_number(state, name, cast):
    """A number field of a loaded design, 0 when it is missing or not a number."""
    try:
        return cast(getattr(state, name, 0) or 0)
    except (TypeError, ValueError):
        return cast(0)


def _set_item_enabled(combo, index, enabled):
    item = combo.model().item(index)
    if item is not None:
        item.setEnabled(enabled)
        # also grey the text so an unavailable entry reads as disabled
        item.setForeground(QtGui.QBrush() if enabled
                           else QtGui.QBrush(_DISABLED_GREY))


class TopBar(QtWidgets.QWidget):
    changed = QtCore.Signal()
    view_changed = QtCore.Signal(str)
    help_clicked = QtCore.Signal()
    load_clicked = QtCore.Signal()
    export_clicked = QtCore.Signal(str)      # "ngspice" | "vacask" | "xyce"
    load_sch_clicked = QtCore.Signal()       # pick an Xschem testbench
    run_sim_clicked = QtCore.Signal()        # simulate the selected testbench
    reset_clicked = QtCore.Signal()          # restore the freshly-opened state

    def __init__(self, parent=None):
        super().__init__(parent)
        self._n_ports = 0
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        outer.addWidget(self._build_titlebar())
        outer.addWidget(self._build_controls())

    # ---- title bar -------------------------------------------------------
    def _build_titlebar(self):
        # No logo here: the window manager already draws the window icon in its title bar
        # right above. Same side margins as the control strip, so the title lines up with Load.
        bar = QtWidgets.QWidget(); bar.setObjectName("titlebar"); bar.setFixedHeight(34)
        lay = QtWidgets.QHBoxLayout(bar); lay.setContentsMargins(16, 0, 16, 0)
        self.title = QtWidgets.QLabel("S-Parameter to Lumped-Element Netlist Converter")
        self.title.setObjectName("title")
        ver = QtWidgets.QLabel(f"v{__version__}"); ver.setObjectName("version")
        lay.addWidget(self.title); lay.addWidget(ver); lay.addStretch(1)
        vlab = QtWidgets.QLabel("View"); vlab.setObjectName("viewLabel")
        # Both views on screen at once, so the plots are visible as a destination
        # before anything is clicked.  As a drop-down they were one more white
        # field among the settings and the Plot entry only existed once opened.
        self.view = SegmentedSwitch([
            ("design", "Design & Schematic",
             "Result, element values, tolerances, schematic and netlist."),
            ("plot", "Plot",
             "Loaded data against the extracted model, and any imported simulation."),
        ])
        self.view.changed.connect(self.view_changed.emit)
        self.help = QtWidgets.QPushButton("?  Help"); self.help.setObjectName("chip")
        self.help.clicked.connect(self.help_clicked.emit)
        lay.addWidget(vlab); lay.addWidget(self.view); lay.addSpacing(8); lay.addWidget(self.help)
        return bar

    def _labeled(self, text, widget):
        box = QtWidgets.QVBoxLayout(); box.setSpacing(2)
        lab = QtWidgets.QLabel(text); lab.setProperty("class", "fieldLabel")
        box.addWidget(lab); box.addWidget(widget)
        box.addStretch(1)                      # pin label + widget to the top of the row
        return box

    def _labeled_widget(self, text, widget):
        """Like _labeled but wrapped in a QWidget so the whole group (label + widget)
        can be shown/hidden as a unit (used for the structure-specific options)."""
        w = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(w); box.setContentsMargins(0, 0, 0, 0); box.setSpacing(2)
        lab = QtWidgets.QLabel(text); lab.setProperty("class", "fieldLabel")
        box.addWidget(lab); box.addWidget(widget); box.addStretch(1)
        return w

    def _add_row(self, lay, page, items, lead=False):
        """Add `items` to `lay` with a filler in each gap between them (and before the first
        with `lead`), and return the fillers.  An item is a layout, a widget, or a list of
        (widget, stretch) that share one gap.  A page's fillers are kept for _fill_gaps."""
        fillers = []
        for i, item in enumerate(items):
            if i or lead:
                fillers.append(_filler()); lay.addItem(fillers[-1])
            if isinstance(item, QtWidgets.QLayout):
                lay.addLayout(item)
            elif isinstance(item, list):
                for w, stretch in item:
                    lay.addWidget(w, stretch)
            else:
                lay.addWidget(item)
        if page is not None:
            self._page_fillers[page] = fillers
        return fillers

    def eventFilter(self, obj, event):
        # the controls row: refill on a new width, and when a control's width changed
        if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.LayoutRequest):
            self._fill_gaps(obj.width() if event.type() == QtCore.QEvent.LayoutRequest
                            else event.size().width())
        return super().eventFilter(obj, event)

    def _fill_gaps(self, width):
        """Spread the spare width of the controls row over its gaps: one share per gap, the
        gaps inside the mode page included, _DIVIDER_SHARE shares and the rounding remainder
        at the divider.  Reset then ends under Help.

        The bare widths are the current hints minus the current fillers, so a control that
        changed width (the run status) counts.  The mode stack is as wide as its widest page,
        so that page's gaps are the stack's shares, and no other page grows wider."""
        lay = self._controls.layout()

        def width_of(fillers):
            return sum(f.sizeHint().width() for f in fillers)
        bare = {p: p.layout().sizeHint().width() - width_of(fl)
                for p, fl in self._page_fillers.items()}
        widest = max(bare, key=bare.get)
        stack_fill = (max(p.layout().sizeHint().width() for p in self._page_fillers)
                      - bare[widest])
        base = (lay.sizeHint().width() - width_of(self._fillers) - width_of(self._div_fillers)
                - stack_fill)
        shares = (len(self._fillers) + _DIVIDER_SHARE * len(self._div_fillers)
                  + len(self._page_fillers[widest]))
        share, rest = divmod(max(0, width - base), shares)

        sizes = {f: share for f in self._fillers}
        sizes[self._div_fillers[0]] = _DIVIDER_SHARE * share + rest // 2
        sizes[self._div_fillers[1]] = _DIVIDER_SHARE * share + rest - rest // 2
        room = bare[widest] + len(self._page_fillers[widest]) * share
        for page, fl in self._page_fillers.items():
            each = min(share, max(0, room - bare[page]) // len(fl)) if fl else 0
            sizes.update((f, each) for f in fl)
        changed = [f for f, w in sizes.items() if f.sizeHint().width() != w]
        if not changed:                # also what ends the round trip through LayoutRequest
            return
        for f in changed:
            f.changeSize(sizes[f], 0, QtWidgets.QSizePolicy.Preferred,
                         QtWidgets.QSizePolicy.Minimum)
        for page in self._page_fillers:
            page.layout().invalidate(); page.updateGeometry()
        self.mode_stack.updateGeometry()
        lay.invalidate()

    # ---- controls --------------------------------------------------------
    def _build_controls(self):
        bar = QtWidgets.QWidget(); bar.setObjectName("topbar")
        self._controls = bar
        lay = QtWidgets.QHBoxLayout(bar); lay.setContentsMargins(16, 8, 16, 10); lay.setSpacing(_GAP)

        self.load = QtWidgets.QPushButton("Load .sNp")
        self.load.setObjectName("primary"); self.load.setFixedHeight(30)
        self.load.setIcon(_load_icon()); self.load.setIconSize(QtCore.QSize(16, 16))
        self.load.clicked.connect(self.load_clicked.emit)

        self.mode = FitComboBox("Universal (any N-port)")
        self.mode.addItem("Universal (any N-port)", "universal")
        self.mode.addItem("Structure-specific", "structure")

        self.structure = FitComboBox("MIM capacitor")
        self._struct_ports = {}
        self._struct_wideband = {}         # fitted over the band: no f_ext
        for key, name, nports in structure_items():
            self.structure.addItem(name, key); self._struct_ports[key] = nports
            self._struct_wideband[key] = get_structure(key).wideband

        # extraction frequency (structure modes). Accepts eng. notation e.g. '10 GHz'
        self.f_ext = QtWidgets.QLineEdit("10 GHz"); self.f_ext.setFixedWidth(92)
        self.f_ext.setToolTip("Frequency at which the lumped element values are extracted.")
        self._f_extract_hz = 10e9

        # RLGC ladder stage count (transmission-line model only)
        self.stages = QtWidgets.QSpinBox(); self.stages.setRange(1, 10); self.stages.setValue(2)
        self.stages.setFixedWidth(70)
        self.stages.setToolTip("Number of RLGC ladder stages, 1 to 10 (transmission-line model).")

        # Wilkinson isolation resistor / branch-line resistive loss (model-specific)
        self.iso_r = QtWidgets.QCheckBox("Isolation R"); self.iso_r.setChecked(True)
        self.iso_r.setToolTip("Include the modelled resistance (Wilkinson isolation "
                              "resistor 2*Z0, or branch-line arm loss).\n"
                              "Uncheck to drop it.")
        # reserve room for the longest label so the option slot width never changes
        self.iso_r.setMinimumWidth(
            self.iso_r.fontMetrics().horizontalAdvance("Resistive loss") + 28)

        # wideband inductors (fitted over the band, no f_ext), on their own page below.  The
        # tick boxes are two lines like 'Enforce passivity', which is what fits all four.
        self.basic = QtWidgets.QCheckBox("Basic\nmodel"); self.basic.setObjectName("wrapCheck")
        self.basic.setToolTip(
            "Fit the fixed basic topology: 1 coil segment, 1 skin section and no\n"
            "substrate coupling, so every fit has the same elements (e.g. for data tables).\n"
            "Untick to let the fit add segments, a second skin section and the substrate\n"
            "coupling where the data needs them.")
        self.coil_segments = QtWidgets.QComboBox()
        self.center_tap = QtWidgets.QComboBox()
        for combo in (self.coil_segments, self.center_tap):
            for text, n in (("auto", 0), ("1", 1), ("2", 2), ("3", 3)):
                combo.addItem(text, n)
        self.coil_segments.setToolTip(
            "Coil segments of the model. auto lets the fit pick the fewest of 1, 2 and 3\n"
            "that fit within 10 % of the best. A fixed count gives every fit the same\n"
            "topology and netlist size. 'Basic model' fixes it at 1.")
        self.center_tap.setToolTip(
            "Port of the center tap. auto takes the port the data puts in the middle of\n"
            "the coil, where the two coil ends share the weakest transfer admittance.\n"
            "Set it when the Conversion panel names a different port than you expect.")
        self._segments_pinned = False        # Segments shows 1 while 'Basic model' is ticked
        self._segments_before_basic = 0      # and gets this index back when it is unticked
        self.peak_q = QtWidgets.QCheckBox("Peak-Q\nweight"); self.peak_q.setObjectName("wrapCheck")
        self.peak_q.setToolTip(
            f"Weight L and Q up to {1 + DEFAULT_PEAK_Q_WEIGHT:g}x where the data's Q is at "
            f"least {PEAK_Q_LEVEL} x its peak,\n"
            "e.g. for a VCO tank. On 9 datasets this halved the error of the peak Q, at a\n"
            "little more error elsewhere. The CLI takes other weights (--peak-q-weight).")
        self.measured = QtWidgets.QCheckBox("Measured\ndata")
        self.measured.setObjectName("wrapCheck")
        self.measured.setToolTip(
            "For measured or FDTD data: substrate (shunt) errors below "
            f"{DEFAULT_SHUNT_ACCURACY:g} x the series branch\n"
            "are tolerated, so noise at low frequency cannot pull the substrate values off.\n"
            "Clean EM data (e.g. Palace) does not need it. The CLI takes other values\n"
            "(--shunt-accuracy).")

        self.order = QtWidgets.QSpinBox(); self.order.setRange(2, 40); self.order.setValue(6)
        self.order.setFixedWidth(70)          # two digits and the arrows, 66 clipped "13"
        self.order.setToolTip(
            "Largest model order the vector fit may grow to, counted as\n"
            "n_real + 2 x n_complex, the number of internal states per port in the\n"
            "netlist. The Result panel reports the order the fit settled on and,\n"
            "in brackets, its pole count, where a conjugate pair counts once.\n"
            "Raise it for a closer fit and a longer netlist.\n"
            "With 'Fixed order' ticked it is the order of the fit, not a limit.")

        # next to Max order, whose meaning it changes from a limit to the order itself
        self.fixed_order = QtWidgets.QCheckBox("Fixed\norder")
        self.fixed_order.setObjectName("wrapCheck")
        self.fixed_order.setChecked(False)
        self.fixed_order.setToolTip(
            "Fit once at exactly 'Max order', without adding or removing poles.\n"
            "For a file whose order in the Result panel stops rising with Max order\n"
            "while the RMS error is still too large. Keep the order well below the\n"
            "number of frequency points, since the RMS error is taken only there.\n"
            "Untick to let the fit search for an order up to Max order.")

        # two lines: the bar is wide enough as it is, and the box reads the same
        self.passive = QtWidgets.QCheckBox("Enforce\npassivity")
        self.passive.setObjectName("wrapCheck")      # indicator at the top, see style.py
        self.passive.setChecked(True)
        self.passive.setToolTip(
            "Bring the fit's worst singular value to or below the Passivity ceiling,\n"
            "by the convex refit or by perturbation, whichever ends closer to the data.\n"
            "At 1.00 a transient run cannot draw energy out of it.\n"
            "It costs fit accuracy. Untick to export the raw fit untouched, whatever it\n"
            "measures.")

        # Passivity ceiling: the sigma_max the enforcement works towards.  It only means
        # something while enforcement is running, so the field is greyed and pinned to the
        # default when 'Enforce passivity' is off (see universal.effective_ceiling, which
        # is the single source of that rule).
        self._p_ceiling = PASSIVITY_CEILING_DEFAULT
        self.p_ceiling = QtWidgets.QLineEdit(); self.p_ceiling.setFixedWidth(76)
        self.p_ceiling.setToolTip(
            "Largest singular value the enforced model is allowed to keep.\n"
            f"{PASSIVITY_CEILING_MIN:.2f} is strict passivity: the model can never "
            "deliver more power than it absorbs.\n"
            "A higher ceiling leaves that much gain at the model's worst frequency and "
            "buys back\naccuracy in exchange, since the enforcement has less to "
            "correct.\n"
            "A ceiling above what the fit already measures leaves it untouched.\n"
            f"Range {PASSIVITY_CEILING_MIN:.2f} to {PASSIVITY_CEILING_MAX:.2f}. A value "
            "outside it is replaced by the limit it overshot.\n"
            "Only applies while 'Enforce passivity' is ticked.")
        self._set_ceiling(PASSIVITY_CEILING_DEFAULT)           # show the default, not an empty box

        # built like 'Enforce passivity', two lines and the indicator pinned to the top
        self.thermal_noise = QtWidgets.QCheckBox("Thermal\nnoise")
        self.thermal_noise.setObjectName("wrapCheck")
        self.thermal_noise.setChecked(False)
        self.thermal_noise.setToolTip(
            "Add the passive's own thermal noise, kT(I - S S^H) at the ports, as a\n"
            "generator computed from the fit and appended to the netlist. The fitted\n"
            "network and its S-parameters stay exactly as they are.\n"
            "It needs a strictly passive model, so keep 'Enforce passivity' ticked\n"
            "and the Passivity ceiling at 1.00.\n"
            "Untick for the noiseless (ideal) model, whose resistors carry noisy=0.")

        # structure-specific options live in their own containers so each can be shown
        # only for the structure it belongs to (otherwise hidden entirely)
        self.stages_box = self._labeled_widget("Stages", self.stages)
        self.iso_r_box = self._labeled_widget("", self.iso_r)
        # a stacked slot sized to its widest page holds whichever option applies, so
        # selecting one never changes the bar width (window opens wide and stays put)
        self.opt_box = QtWidgets.QStackedWidget()
        self._opt_empty = QtWidgets.QWidget()
        for w in (self._opt_empty, self.stages_box, self.iso_r_box):
            self.opt_box.addWidget(w)

        # the controls between Structure and the divider depend on the mode: universal
        # shows max order + passivity, structure shows f_ext + the option, and a wideband
        # inductor its own four.  A stack holds the pages and reserves the widest, so the
        # bar width and the divider position never change with the mode either.
        # Each page has a filler in every gap, see _fill_gaps.  A spacer adds no spacing of its
        # own, so a gap is _GAP plus its filler.
        self._page_fillers = {}
        self.uni_page = QtWidgets.QWidget()
        up = QtWidgets.QHBoxLayout(self.uni_page); up.setContentsMargins(0, 0, 0, 0)
        up.setSpacing(_GAP)
        self._add_row(up, self.uni_page, [self._labeled("Max order", self.order),
                                          self._labeled("", self.fixed_order),
                                          self._labeled("", self.passive),
                                          self._labeled("Passivity ceiling", self.p_ceiling),
                                          self._labeled("", self.thermal_noise)])
        up.addStretch(1)
        self.struct_page = QtWidgets.QWidget()
        sp = QtWidgets.QHBoxLayout(self.struct_page); sp.setContentsMargins(0, 0, 0, 0)
        sp.setSpacing(_GAP)
        self._add_row(sp, self.struct_page, [self._labeled("<i>f</i><sub>ext</sub>", self.f_ext),
                                             self.opt_box])
        sp.addStretch(1)
        # The drop-down takes whatever width the page has to spare, instead of a stretch at
        # the end, so the gap to the fit range is the same as every other gap in the strip.
        # Segments for the 2-port, Center tap for the center-tapped model.
        self.wide_page = QtWidgets.QWidget()
        wp = QtWidgets.QHBoxLayout(self.wide_page); wp.setContentsMargins(0, 0, 0, 0)
        wp.setSpacing(_GAP)
        self.segments_box = self._labeled_widget("Segments", self.coil_segments)
        self.ct_box = self._labeled_widget("Center tap", self.center_tap)
        # Segments and Center tap share one gap: only one of them is ever shown.
        self._add_row(wp, self.wide_page, [self._labeled("", self.basic),
                                           [(self.segments_box, 1), (self.ct_box, 1)],
                                           self._labeled("", self.peak_q),
                                           self._labeled("", self.measured)])
        self.mode_stack = QtWidgets.QStackedWidget()
        for page in (self.uni_page, self.struct_page, self.wide_page):
            self.mode_stack.addWidget(page)

        # fit range: the band of the loaded file the model is fitted to.  It applies to
        # both modes, so it sits outside the mode stack.  Both fields are in GHz (the
        # unit is in the group label, so there is nothing to type but the number) and
        # are filled with the loaded file's own span, so the band on screen is always
        # the band being fitted.  An emptied field means "open on that side".
        self._f_min_hz = None
        self._f_max_hz = None
        self._band_shown = ["", ""]        # text last written, to spot an untouched field
        self.f_min = QtWidgets.QLineEdit(); self.f_min.setFixedWidth(56)
        self.f_max = QtWidgets.QLineEdit(); self.f_max.setFixedWidth(56)
        self.f_min.setPlaceholderText("start"); self.f_max.setPlaceholderText("stop")
        band_tip = ("Frequency band the model is fitted to, in GHz (both modes).\n"
                    "Starts at the loaded file's own range, e.g. 120 to 200.\n"
                    "Narrow it to spend the model order on the band you operate in.")
        for w in (self.f_min, self.f_max):
            w.setToolTip(band_tip)
        band = QtWidgets.QWidget()
        bl = QtWidgets.QHBoxLayout(band)
        bl.setContentsMargins(0, 0, 0, 0); bl.setSpacing(4)
        to_lbl = QtWidgets.QLabel("to"); to_lbl.setProperty("class", "fieldLabel")
        bl.addWidget(self.f_min); bl.addWidget(to_lbl); bl.addWidget(self.f_max)
        # The DC pin tick box sits on the caption line, in width the two fields already take,
        # since the narrowest bar has to fit a 1920 px screen (see _GAP),
        # and at the caption's own height, so the fields stay in line with the strip.
        self.dc_pin = QtWidgets.QCheckBox("DC pin")
        self.dc_pin.setObjectName("captionCheck")
        self.dc_pin.setProperty("class", "fieldLabel")
        self.dc_pin.setChecked(True)
        self.dc_pin.setToolTip(
            "Universal mode, a file with a 0 Hz sample: pin the model to it.\n"
            "A correction below 160 Hz makes the model's DC admittance the file's,\n"
            "a coil's DC resistance included, where the fit alone extrapolates to it.\n"
            "It moves the fitted band by less than the fit's own error.\n"
            "Untick to leave the DC point to the fit.")
        band_lab = QtWidgets.QLabel("Fit range (GHz)"); band_lab.setProperty("class", "fieldLabel")
        caption = QtWidgets.QWidget()
        cl = QtWidgets.QHBoxLayout(caption); cl.setContentsMargins(0, 0, 0, 0); cl.setSpacing(4)
        cl.addWidget(band_lab); cl.addStretch(1); cl.addWidget(self.dc_pin)
        # the fields set the box width, never the caption line (a font with wider glyphs
        # would otherwise widen the whole bar)
        caption.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.dc_pin.setFixedHeight(band_lab.sizeHint().height())
        self.band_box = QtWidgets.QWidget()
        bb = QtWidgets.QVBoxLayout(self.band_box); bb.setContentsMargins(0, 0, 0, 0)
        bb.setSpacing(2)
        bb.addWidget(caption); bb.addWidget(band); bb.addStretch(1)
        self.band_box.setToolTip(band_tip)

        # fixed vertical divider between the conversion controls and the action buttons
        self.sep = QtWidgets.QFrame(); self.sep.setFixedWidth(1)
        self.sep.setStyleSheet(f"background-color:{PANEL_BORDER};")
        self.sep.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Expanding)

        # Export lives here (not in the netlist panel) so it is reachable from the Plot view
        # too.  One button with a menu, since a button per dialect does not fit the bar.
        self.export = QtWidgets.QPushButton("Export")
        self.export.setObjectName("primary"); self.export.setFixedHeight(30)
        self.export.setProperty("hasMenu", True)
        self.export.setToolTip("Write the finished conversion to a netlist file, in the "
                               "dialect picked from the menu.")
        self.export_menu = QtWidgets.QMenu(self.export)
        self.export_actions = {}
        for dialect, text in (("ngspice", "Ngspice (.spice)"), ("vacask", "VACASK (.inc)"),
                              ("xyce", "Xyce (.cir)")):
            act = self.export_menu.addAction(text)
            act.triggered.connect(lambda _=False, d=dialect: self.export_clicked.emit(d))
            self.export_actions[dialect] = act
        self.export.setMenu(self.export_menu)

        # Xschem testbench: load a .sch and simulate it. Only usable if xschem
        # is installed (checked once), otherwise both are greyed out
        self.load_sch = QtWidgets.QPushButton("Load .sch")
        self.load_sch.setObjectName("primary"); self.load_sch.setFixedHeight(30)
        self.load_sch.setIcon(_load_icon()); self.load_sch.setIconSize(QtCore.QSize(16, 16))
        # simulator used to run the loaded testbench through xschem
        self.simulator = QtWidgets.QComboBox()
        for key in xschem.SIMULATORS:
            self.simulator.addItem(xschem.NAMES[key], key)
        self.simulator.setFixedWidth(120)
        self.simulator.setToolTip("Simulator that runs the loaded testbench.\n"
                                  "Auto-set from the testbench name when one is loaded.")
        self.run_sim = QtWidgets.QPushButton("Run Simulation")
        self.run_sim.setFixedHeight(30)
        # when off, the run suppresses the simulator's interactive console + plot windows
        # two lines, like 'Enforce passivity', so the bar stays narrow and the two tick
        # boxes are the same shape (which is what puts them on the same line)
        self.sim_output = QtWidgets.QCheckBox("Show\noutput")
        self.sim_output.setObjectName("wrapCheck")   # indicator at the top, see style.py
        self.sim_output.setChecked(False)
        self.sim_output.setToolTip(
            "Show the simulator's console and plot windows during the run.\n"
            "Uncheck to run quietly (results are still imported into the plot).")
        # 'successful!' / 'failed!' shown after a run, in the caption slot above the box
        self.sim_status = QtWidgets.QLabel("")
        self.sim_status.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignBottom)
        # a field caption, so its slot is exactly as tall as every other caption in the
        # bar and the tick box below it lines up with 'Enforce passivity' at any DPI.
        # set_sim_status only overrides colour and weight, never the size.
        self.sim_status.setProperty("class", "fieldLabel")
        if not xschem.available():
            tip = "Xschem was not found on PATH"
            self.sim_output.setEnabled(False); self.sim_output.setToolTip(tip)
            for b in (self.load_sch, self.run_sim):
                b.setEnabled(False); b.setToolTip(tip)

        self.reset = QtWidgets.QPushButton("  Reset")
        self.reset.setIcon(_reset_icon()); self.reset.setIconSize(QtCore.QSize(16, 16))
        self.reset.setFixedHeight(30)
        self.reset.setToolTip("Return to the freshly opened window: default settings, the "
                              "launch file (or the bundled example),\nno testbench and no "
                              "simulation overlay.")

        # 'Show output' is built exactly like 'Enforce passivity' (caption slot, then the
        # two-line box), which is what puts the two tick boxes on the same line.  The run
        # status takes the caption slot, empty otherwise: below the box it would have made
        # the whole bar a line taller, and the colour already reads as a status.
        sim_box = QtWidgets.QVBoxLayout(); sim_box.setSpacing(2)
        sim_box.addWidget(self.sim_status)
        sim_box.addWidget(self.sim_output)
        sim_box.addStretch(1)

        lay.addLayout(self._labeled("", self.load))
        lay.addSpacing(6)
        self._fillers = self._add_row(lay, None, [
            self._labeled("Mode", self.mode),
            self._labeled("Structure", self.structure),
            self.mode_stack,                   # f_ext+option (structure) or order+passivity
            self.band_box], lead=True)         # fit range (both modes)
        # the divider: a wider gap on each side, which also takes a bigger share
        self._div_fillers = [_filler(), _filler()]
        lay.addSpacing(_DIVIDER_PAD); lay.addItem(self._div_fillers[0])
        lay.addWidget(self.sep)
        lay.addSpacing(_DIVIDER_PAD); lay.addItem(self._div_fillers[1])
        self._fillers += self._add_row(lay, None, [
            self._labeled("", self.export), self._labeled("", self.load_sch),
            self._labeled("Simulator", self.simulator), self._labeled("", self.run_sim),
            sim_box, self._labeled("", self.reset)])
        # takes what the fillers leave over, nothing once they have settled
        lay.addStretch(1)
        bar.installEventFilter(self)

        self.mode.currentIndexChanged.connect(self._on_change)
        self.structure.currentIndexChanged.connect(self._on_change)
        self.f_ext.editingFinished.connect(self._on_fext)
        self.f_min.editingFinished.connect(self._on_band)
        self.f_max.editingFinished.connect(self._on_band)
        self.stages.valueChanged.connect(lambda _=None: self.changed.emit())
        self.iso_r.toggled.connect(lambda _=None: self.changed.emit())
        self.basic.toggled.connect(self._on_change)         # also pins Segments at 1
        self.coil_segments.currentIndexChanged.connect(lambda _=None: self.changed.emit())
        self.center_tap.currentIndexChanged.connect(lambda _=None: self.changed.emit())
        self.peak_q.toggled.connect(lambda _=None: self.changed.emit())
        self.measured.toggled.connect(lambda _=None: self.changed.emit())
        self.order.valueChanged.connect(lambda _=None: self.changed.emit())
        self.fixed_order.toggled.connect(lambda _=None: self.changed.emit())
        self.passive.toggled.connect(self._on_change)      # also greys the ceiling field
        self.p_ceiling.editingFinished.connect(self._on_ceiling)
        self.thermal_noise.toggled.connect(lambda _=None: self.changed.emit())
        self.dc_pin.toggled.connect(lambda _=None: self.changed.emit())
        self.load_sch.clicked.connect(self.load_sch_clicked.emit)
        self.run_sim.clicked.connect(self.run_sim_clicked.emit)
        self.reset.clicked.connect(self.reset_clicked.emit)
        self._apply_constraints()
        return bar

    # ---- reset / view helpers --------------------------------------------
    def reset_controls(self):
        """Restore every control to its default, without triggering a recompute.

        Also unticks 'Show output' and clears the run-status label so the bar
        matches a freshly-opened window. The caller recomputes once."""
        widgets = (self.mode, self.structure, self.stages, self.iso_r, *self._wideband_widgets(),
                   self.order, self.fixed_order, self.passive, self.thermal_noise, self.dc_pin,
                   self.sim_output, self.simulator)
        for w in widgets:
            w.blockSignals(True)
        self.mode.setCurrentIndex(0)                       # universal
        si = self.structure.findData("inductor-pi")
        if si >= 0:
            self.structure.setCurrentIndex(si)
        self.stages.setValue(2)
        self.iso_r.setChecked(True)
        self.basic.setChecked(False)
        self._segments_before_basic = 0
        for combo in (self.coil_segments, self.center_tap):
            combo.setCurrentIndex(0)                       # auto
        self.peak_q.setChecked(False)
        self.measured.setChecked(False)
        self.order.setValue(6)
        self.fixed_order.setChecked(False)
        self.passive.setChecked(True)
        self.thermal_noise.setChecked(False)
        self.dc_pin.setChecked(True)
        self._set_ceiling(PASSIVITY_CEILING_DEFAULT)
        self.sim_output.setChecked(False)
        self.simulator.setCurrentIndex(0)                  # Ngspice
        for w in widgets:
            w.blockSignals(False)
        self._set_fext(10e9)                               # default extraction freq
        self._set_band(None, None)                         # full range again
        self.clear_sim_status()
        self._apply_constraints()

    def set_simulator(self, key):
        """Select the simulator (a key of xschem.SIMULATORS), e.g. from the testbench name."""
        i = self.simulator.findData(key)
        if i >= 0:
            self.simulator.setCurrentIndex(i)

    def set_view(self, name):
        """Select the Design (name='design') or Plot (name='plot') view.

        Emits `view_changed` when it moves the switch, which is how the window
        follows a view chosen in code (the plot pop-out, dock and reset paths)."""
        self.view.set_current("design" if name == "design" else "plot")

    def set_sim_status(self, text, ok):
        """Show the run outcome: status text and the Run Simulation button in JKU
        green (ok) or red, the button white + bold like the primary buttons."""
        self.sim_status.setText(text)
        self.sim_status.setStyleSheet(
            f"color:{JKU_GREEN if ok else JKU_RED}; font-weight:700;")
        self.run_sim.setObjectName("runOk" if ok else "runFail")
        self._repolish(self.run_sim)

    def set_sim_progress(self, text):
        """Show a neutral in-progress status (e.g. 'running...') in grey, leaving the
        button at its default colour. It doubles as the Stop button while a run is on."""
        self.sim_status.setText(text)
        self.sim_status.setStyleSheet(f"color:{JKU_GRAY}; font-weight:600;")
        self.run_sim.setObjectName("")
        self._repolish(self.run_sim)

    def clear_sim_status(self):
        self.sim_status.setText("")
        self.run_sim.setObjectName("")           # back to the default button colour
        self._repolish(self.run_sim)

    @staticmethod
    def _repolish(w):
        """Re-evaluate the stylesheet after an objectName change."""
        w.style().unpolish(w); w.style().polish(w); w.update()

    def set_values(self, state):
        """Apply a ConverterState to the controls (e.g. after loading a design).

        Signals are blocked so this does not trigger a recompute. The caller
        recomputes once afterwards.
        """
        widgets = (self.mode, self.structure, self.stages, self.iso_r, *self._wideband_widgets(),
                   self.order, self.fixed_order, self.passive, self.thermal_noise, self.dc_pin)
        for w in widgets:
            w.blockSignals(True)
        mi = self.mode.findData(state.mode)
        if mi >= 0:
            self.mode.setCurrentIndex(mi)
        si = self.structure.findData(state.structure_key)
        if si >= 0:
            self.structure.setCurrentIndex(si)
        self.stages.setValue(int(state.n_segments))
        self.iso_r.setChecked(bool(state.iso_resistor))
        # the wideband options the GUI has controls for.  A value only the CLI can set (5
        # segments, another weight) shows as the nearest control state and is replaced by
        # it on the next pull, so what the window converts is always what it shows.
        self.basic.setChecked(bool(getattr(state, "basic_model", False)))
        self._segments_pinned = False         # the design's own count, pinned again below
        self.coil_segments.setEnabled(True)
        for combo, name in ((self.coil_segments, "coil_segments"),
                            (self.center_tap, "center_tap")):
            combo.setCurrentIndex(max(combo.findData(_state_number(state, name, int)), 0))
        self._segments_before_basic = self.coil_segments.currentIndex()
        self.peak_q.setChecked(_state_number(state, "peak_q_weight", float) > 0)
        self.measured.setChecked(_state_number(state, "shunt_accuracy", float) > 0)
        self.order.setValue(int(state.max_order))
        self.fixed_order.setChecked(bool(getattr(state, "fixed_order", False)))
        self.passive.setChecked(bool(state.enforce_passivity))
        self.thermal_noise.setChecked(bool(getattr(state, "thermal_noise", False)))
        self.dc_pin.setChecked(bool(getattr(state, "dc_pin", True)))
        for w in widgets:
            w.blockSignals(False)
        self._set_ceiling(state.passivity_ceiling)
        self._set_fext(float(state.f_extract))
        self._set_band(state.f_min, state.f_max)
        self._apply_constraints()

    # ---- constraints -----------------------------------------------------
    def set_ports(self, n_ports):
        self._n_ports = n_ports
        self._apply_constraints()

    def _apply_constraints(self):
        is_struct = self.mode.currentData() == "structure"
        # nothing aims at the ceiling without enforcement, so the field greys out and
        # returns to its default, keeping what is shown equal to what the fit uses
        if self.passive.isChecked():
            self.p_ceiling.setEnabled(True)
        else:
            self.p_ceiling.setEnabled(False)
            if self._p_ceiling != PASSIVITY_CEILING_DEFAULT:
                self._set_ceiling(PASSIVITY_CEILING_DEFAULT)
        self.structure.setEnabled(is_struct)       # greyed in universal mode
        self.dc_pin.setEnabled(not is_struct)      # structure models drop the 0 Hz point
        # grey structures that don't match the loaded port count
        cur = self.structure.currentIndex()
        first_ok = None
        cur_ok = False
        for i in range(self.structure.count()):
            key = self.structure.itemData(i)
            ok = (self._n_ports == 0) or (self._struct_ports.get(key) == self._n_ports)
            _set_item_enabled(self.structure, i, ok)
            if ok and first_ok is None:
                first_ok = i
            if i == cur:
                cur_ok = ok
        if is_struct and not cur_ok and first_ok is not None:
            idx = self.structure.findData(default_structure(self._n_ports))
            self.structure.blockSignals(True)
            self.structure.setCurrentIndex(idx if idx >= 0 else first_ok)
            self.structure.blockSignals(False)
        # show the mode's own controls: universal -> order + passivity, structure -> f_ext +
        # option, a wideband inductor -> its own page (fitted over the band, no f_ext)
        key = self.structure.currentData()
        wideband = is_struct and self._struct_wideband.get(key, False)
        self.mode_stack.setCurrentWidget(self.wide_page if wideband
                                         else self.struct_page if is_struct else self.uni_page)
        center_tapped = self._struct_ports.get(key) == 3
        self.segments_box.setVisible(not center_tapped)
        self.ct_box.setVisible(center_tapped)
        self._pin_segments(self.basic.isChecked())
        # structure-specific option: show only the page for the chosen structure
        self.iso_r.setText("Resistive loss" if key == "branchline" else "Isolation R")
        if is_struct and key == "tline-rlgc":               # RLGC line only
            self.opt_box.setCurrentWidget(self.stages_box)
        elif is_struct and key in ("wilkinson-inphase", "branchline"):
            self.opt_box.setCurrentWidget(self.iso_r_box)   # isolation R / resistive loss
        else:
            self.opt_box.setCurrentWidget(self._opt_empty)

    def _wideband_widgets(self):
        return (self.basic, self.coil_segments, self.center_tap, self.peak_q, self.measured)

    def _pin_segments(self, pinned):
        """The basic model has 1 coil segment, so Segments shows 1, greyed, while 'Basic
        model' is ticked, and gets back what it showed before when it is unticked."""
        if pinned == self._segments_pinned:
            return
        combo = self.coil_segments
        combo.blockSignals(True)
        if pinned:
            self._segments_before_basic = combo.currentIndex()
            combo.setCurrentIndex(combo.findData(1))
        else:
            combo.setCurrentIndex(self._segments_before_basic)
        combo.blockSignals(False)
        combo.setEnabled(not pinned)
        self._segments_pinned = pinned

    def _on_change(self, *_):
        self._apply_constraints()
        self.changed.emit()

    def _set_fext(self, hz):
        """Set the extraction-frequency field + stored value (no recompute)."""
        self._f_extract_hz = float(hz)
        self.f_ext.setText(format_eng(hz, "Hz"))
        self.f_ext.setProperty("error", False)
        self._repolish(self.f_ext)

    def show_fext(self, hz):
        """Mirror the actually-used extraction frequency into the field (e.g. the
        auto-detected centre frequency), without triggering a recompute."""
        if hz and abs(float(hz) - self._f_extract_hz) > 1e-3:
            self._set_fext(hz)

    def _set_ceiling(self, value):
        """Set the passivity-ceiling field + stored value (no recompute).

        The value is clamped first, so the field can never show a ceiling outside the
        allowed range, not even from a hand-edited design file."""
        self._p_ceiling = clamp_passivity_ceiling(value)
        self.p_ceiling.setText(f"{self._p_ceiling:.2f}")

    def _on_ceiling(self):
        """Parse the field on edit and recompute when the value actually changed.

        An out-of-range number is replaced by the limit it overshot, so typing 9.9 leaves
        1.20 in the field and typing 0.5 leaves 1.00.  Showing the limit is how someone
        who has not read the tooltip discovers it, and it beats f_ext's red field here
        because this input has only two edges to hit.  Text that is not a number at all
        has no edge to clamp to and falls back to the strict ceiling.  A decimal comma is
        accepted."""
        try:
            v = float(self.p_ceiling.text().strip().replace(",", "."))
        except ValueError:
            v = None
        v = clamp_passivity_ceiling(v)            # out of range -> the nearest limit
        changed = v != self._p_ceiling
        self._set_ceiling(v)                       # also normalises the text, '1,1' -> '1.10'
        if changed:
            self.changed.emit()

    def _on_fext(self):
        """Parse the field on edit, recompute only on a valid, changed value."""
        try:
            v = parse_eng(self.f_ext.text())
            if not v > 0:
                raise ValueError
        except ValueError:
            self.f_ext.setProperty("error", True)      # red field, keep last good value
            self._repolish(self.f_ext)
            return
        self.f_ext.setProperty("error", False)
        self._repolish(self.f_ext)
        if v != self._f_extract_hz:
            self._f_extract_hz = v
            self.changed.emit()

    @staticmethod
    def _ghz_text(hz) -> str:
        """A frequency as the plain GHz number the field shows, e.g. 1.2e11 -> '120'."""
        return f"{float(hz) / 1e9:.6g}"

    @staticmethod
    def _parse_ghz(text):
        """A field entry in GHz as Hz, or None if it is not a positive number.

        The unit lives in the group label, so a bare number is the expected input.  A
        trailing unit somebody typed out of habit is accepted rather than rejected, and
        a decimal comma is read like a decimal point (as the ceiling field does)."""
        t = str(text).strip().replace(",", ".")
        for suffix in ("GHz", "Ghz", "ghz", "G", "g"):
            if t.endswith(suffix):
                t = t[: -len(suffix)].strip()
                break
        try:
            hz = float(t) * 1e9
        except ValueError:
            return None
        return hz if hz > 0 else None

    def _set_band(self, f_min, f_max):
        """Set the fit-range fields + stored values (no recompute).  None clears a
        field, which means "open on that side" (the loaded file's own edge).

        The stored value keeps the full precision it came in with while the field shows
        a rounded GHz number, so redisplaying a file's own edge can never crop the first
        or last sample off the fit."""
        for i, (hz, field, attr) in enumerate(((f_min, self.f_min, "_f_min_hz"),
                                               (f_max, self.f_max, "_f_max_hz"))):
            try:
                hz = None if hz in (None, 0) else float(hz)
            except (TypeError, ValueError):     # a hand-edited design: leave that side open
                hz = None
            setattr(self, attr, hz)
            self._band_shown[i] = "" if hz is None else self._ghz_text(hz)
            field.setText(self._band_shown[i])
            field.setProperty("error", False)
            self._repolish(field)

    def show_band(self, f_min, f_max):
        """Mirror the loaded file's own span into the fit-range fields (no recompute),
        so they are never empty and always name the band that will be fitted."""
        self._set_band(f_min, f_max)

    def _on_band(self):
        """Parse both fit-range fields on edit, recompute only on a valid, changed band.

        Entries are in GHz.  An emptied field is a valid input (that side follows the
        data).  Text that is not a number turns the field red and the last good value is
        kept, exactly like f_ext.  A field still holding exactly what was written into it
        keeps its stored value untouched, so the rounding in the display never becomes
        the band.  Whether the band itself makes sense against the loaded file is decided
        by the converter, which reports it in the Conversion panel."""
        band = []
        for i, (field, attr) in enumerate(((self.f_min, "_f_min_hz"),
                                           (self.f_max, "_f_max_hz"))):
            text = field.text().strip()
            if text == self._band_shown[i]:          # untouched, keep the exact value
                band.append(getattr(self, attr))
                ok = True
            elif not text:
                band.append(None)
                ok = True
            else:
                v = self._parse_ghz(text)
                ok = v is not None
                band.append(v if ok else getattr(self, attr))
            field.setProperty("error", not ok)
            self._repolish(field)
        changed = tuple(band) != (self._f_min_hz, self._f_max_hz)
        self._f_min_hz, self._f_max_hz = band
        # Normalise the display whatever happened, not only on a change: re-entering the
        # same frequency as '150 GHz' would otherwise leave the unit standing in the field.
        for i, (hz, field) in enumerate(((band[0], self.f_min), (band[1], self.f_max))):
            if field.property("error"):
                continue                                     # leave rejected text to fix
            self._band_shown[i] = "" if hz is None else self._ghz_text(hz)
            if field.text().strip() != self._band_shown[i]:
                field.setText(self._band_shown[i])           # '150 GHz' -> '150'
        if changed:
            self.changed.emit()

    def values(self) -> dict:
        # the center-tapped page has no Segments, so its hidden count stays out of that fit
        segments_shown = (not self.basic.isChecked()
                          and self._struct_ports.get(self.structure.currentData()) != 3)
        return {
            "mode": self.mode.currentData(),
            "structure_key": self.structure.currentData(),
            "f_extract": self._f_extract_hz,
            "n_segments": int(self.stages.value()),
            "iso_resistor": bool(self.iso_r.isChecked()),
            "basic_model": bool(self.basic.isChecked()),
            "coil_segments": int(self.coil_segments.currentData()) if segments_shown else 0,
            "substrate": "auto",                 # CLI only (--substrate)
            "peak_q_weight": DEFAULT_PEAK_Q_WEIGHT if self.peak_q.isChecked() else 0.0,
            "shunt_accuracy": DEFAULT_SHUNT_ACCURACY if self.measured.isChecked() else 0.0,
            "center_tap": int(self.center_tap.currentData()),
            "max_order": int(self.order.value()),
            "fixed_order": bool(self.fixed_order.isChecked()),
            "enforce_passivity": bool(self.passive.isChecked()),
            "passivity_ceiling": float(self._p_ceiling),
            "thermal_noise": bool(self.thermal_noise.isChecked()),
            "dc_pin": bool(self.dc_pin.isChecked()),
            "f_min": self._f_min_hz,
            "f_max": self._f_max_hz,
        }
