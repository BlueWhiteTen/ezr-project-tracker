"""Costing calculation helpers (weights, picking references, component prices).
Split out of costing.py; costing.py re-exports everything here so existing imports keep working."""
import math
import random
from django.conf import settings
from django.utils import timezone
from django.db.models import Max
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import JsonResponse, HttpResponse
from django.db.models import Q, F as models_F, Count
from django.views.decorators.http import require_POST
from datetime import date, timedelta
import json

from ..models import Project, ProjectLog, Customer, Comment, Message, Notification, TeamMessage, StaffProfile, LeaveRequest, InstallationReport, ReportPhoto, SatisfactionNote, CustomerProfile, ProjectDocument, Product, PickingList, PickingListItem, PickingTemplate, PickingTemplateItem, MaterialPrice, ProjectCost, ProjectCostLine, UprightAccessory, AccessoryOverride, Reminder, FittingCrew, Supplier, PurchaseOrder, PurchaseOrderLine, StockMovement, FittingNote, ProjectQuote, PriceListItem, QuotePhoto, QuoteAttachedPhoto, ProformaInvoice, DeliveryPhase, ProjectPresence
from ..forms import RegisterForm, ProjectForm
from .utils import _calc_cost_breakdown, _calc_cost_flags, inboard_rail_code, cost_buying_parts
from .utils import short_price_cache as _short_price_cache



# ── Weight estimate ───────────────────────────────────────────────────────────
# The Stock page is the source of truth for weights. This table is only a fallback for
# Trimline parts whose Stock record has no weight yet.
WEIGHT_FALLBACKS = {
    'BTP48':2.0,'BTP60':2.3,'BTP72':2.7,'BTP84':3.2,'BTP96':3.6,'BTP108':4.1,'BTP120':4.5,
    'TP48':2.0,'TP60':2.3,'TP72':2.7,'TP84':3.2,'TP96':3.6,'TP108':4.1,'TP120':4.5,
    'TPC12':0.5,'TPC15':0.5,'TPC18':0.6,'TPC21':0.8,'TPC24':0.9,'TPC27':1.0,'TPC30':1.2,'TPC36':1.3,
    'TFCL36':1.6,'TFCL39.5':1.6,'TFCL48':2.0,
    'TFCV24':1.4,'TFCV30':1.4,'TFCV36':1.5,'TFCV39.5':1.6,'TFCV43.5':1.8,'TFCV48':2.0,
    'TBC36':1.5,'TBC39.5':1.8,'TBC48':2.0,
    'TWB36':2.2,'TWB39.5':3.2,'TWB48':3.2,'TWB60':3.8,'TWB66':4.2,'TWB72':4.6,
    'TCTB18':0.6,'TCTB24':0.8,'TCTB30':1.0,'TCTB36':1.2,
    'SB18':0.6,'SB24':0.8,'SB30':1.0,'SB36':1.2,
    'FP':0.1,'SMFOOT':0.12,'TFP':0.01,
}


def _board_kg_per_sqft(depth_in):
    """Fallback board weight when Stock has none: 15mm chipboard ~1.0 kg/sq ft, and boards
    deeper than 24" are 18mm (~1.2 kg/sq ft)."""
    try:
        return 1.2 if float(depth_in) > 24 else 1.0
    except (TypeError, ValueError):
        return 1.0


def ls_picking_reference(lines):
    """Longspan parts for a set of cost lines {code: qty} (same explosion the picking list uses)."""
    from ..longspan_data import ls_explode_frame, ls_explode_shelf, ls_explode_trolley
    ref = {}
    for line in lines:
        parts = [p.strip() for p in (line.size or '').split(' x ')]
        try:
            if line.line_type == 'ls_frame' and len(parts) == 4:
                got = ls_explode_frame(int(parts[1]), int(parts[2]), float(line.quantity), parts[3])
            elif line.line_type == 'ls_shelf' and len(parts) == 3:
                got = ls_explode_shelf(int(parts[1]), int(parts[2]), float(line.quantity))
            elif line.line_type == 'ls_trolley' and len(parts) == 2:
                got = ls_explode_trolley(int(parts[1]), float(line.quantity))
            else:
                continue
        except (ValueError, IndexError):
            continue
        for code, q in got.items():
            ref[code] = ref.get(code, 0) + q
    return ref


def estimate_cost_weight(lines, picking_ref):
    """Estimated weight (kg) of a costing option, and the codes that had no weight anywhere.
    Order of trust for every part: its weight on the Stock page, then the built-in table,
    then (boards only) a size-based estimate. Parts with no weight at all are reported in
    'missing' and counted as 0, so a gap is visible instead of silent. Covers Trimline and
    Longspan parts, hanging rails/tubes, fixings and accessories."""
    import re as _re
    from .utils import stock_lookup_by_code, resolve_stock_item
    stock = stock_lookup_by_code()
    refs = dict(picking_ref)
    for code, q in ls_picking_reference(lines).items():
        refs[code] = refs.get(code, 0) + q
    total, missing = 0.0, []
    for code, qty in refs.items():
        qty = float(qty)
        ns2 = parse_ns2_key(code)
        if ns2:   # a board that is not stocked: estimate from its size
            w_in, d_in, _desc = ns2
            total += float(w_in) * float(d_in) / 144 * _board_kg_per_sqft(d_in) * qty
            continue
        item = resolve_stock_item(code, stock)
        if item and item.weight is not None and float(item.weight) > 0:
            total += float(item.weight) * qty
            continue
        desc = (item.description if item else '') or ''
        m = _re.match(r'^\s*(\d+)\s*[xX]\s*(\d+)', desc)
        if m and _re.search(r'CHIPBOARD|MELAMINE|MFC|TIMBER DECK|BOARD', desc, _re.I):
            sqft = int(m.group(1)) * int(m.group(2)) / 92903.04
            depth_in = int(m.group(2)) / 25.4
            total += sqft * _board_kg_per_sqft(depth_in) * qty
        elif code.upper() in WEIGHT_FALLBACKS:
            total += WEIGHT_FALLBACKS[code.upper()] * qty
        elif code not in missing:
            missing.append(code)
    return {'total': round(total, 1), 'missing': sorted(missing)}


def generate_picking_reference(lines, selected_accessories=None, wall_fixings=0, back_to_back=0, mobile_bases=0):
    from collections import defaultdict
    # Local import avoids a circular import — picking.py imports from this
    # module at the top level, so this can't be a module-level import.
    from .picking import BACK_TO_BACK_KIT, MOBILE_BASE_KIT, SM_FOOT_FIXINGS, WALL_FIXING_KIT
    items = defaultdict(float)
    selected_accessories = selected_accessories or []
    for line in lines:
        qty = float(line.quantity)
        if line.line_type == 'frame':
            # size stored as: "frame x HEIGHT x DEPTH x PREFIX"
            size_parts = [p.strip() for p in line.size.split(' x ')] if line.size else []
            h = size_parts[1] if len(size_parts) >= 3 else None
            d = size_parts[2] if len(size_parts) >= 3 else None
            post_prefix = size_parts[3] if len(size_parts) == 4 else 'BTP'
            if h and d and h in HEIGHT_MAP and d in DEPTH_MAP:
                _, n = HEIGHT_MAP[h]
                conn_code = DEPTH_MAP[d]
                items[f'{post_prefix}{h}'] += qty * 2
                items[conn_code] += qty * n
                if ' x SM' in (line.size or ''):
                    items['SMFOOT'] += qty * 2
        elif line.line_type == 'shelf':
            # size stored as: "tfcv x WIDTH x DEPTH" or "twb x WIDTH x DEPTH"
            raw = (line.size or '').replace('"', '').replace('”', '').strip()
            size_parts = [p.strip() for p in raw.split(' x ')]
            if len(size_parts) == 3:
                stype, w, d = size_parts
                stype = stype.lower()
                melamine = line.melamine
                # Board: use the real Stock code if this size/material is
                # actually stocked; otherwise a synthetic NS2::WxD[MFC] key
                # that the enrichment step turns into a generic NS2
                # non-stock line with the size and material spelled out.
                # Skipped entirely when No Deck is set — that shelf level
                # gets mesh/FR MDF/steel sourced separately, not a board
                # from us, so it shouldn't appear on the picking list.
                if not line.no_deck:
                    real_code = board_stock_code(w, d, melamine)
                    if real_code:
                        items[real_code] += qty
                    else:
                        ns2_key = f'NS2::{w}X{d}{"MFC" if melamine else ""}'
                        items[ns2_key] += qty
                # Connector/beam — still needed structurally either way
                if stype == 'tfcv':
                    items[f'TFCV{w}'] += qty
                elif stype == 'twb':
                    items[f'TWB{w}'] += qty
        elif line.line_type == 'inhang':
            # Description: "Inboard Hanging 48" x 18""
            # 2 rail supports (HRS{depth}) + 1 tube per set (2 tubes for 30" and 36" depths). No feet.
            # The real Stock code is HRS{depth}/3N (21, 24, 27); see inboard_rail_code().
            parts = line.description.replace('"','').split('x')
            if len(parts) >= 2:
                depth_str = parts[-1].strip().split()[0]  # last number
                try:
                    depth = str(int(float(depth_str)))
                    hrs_code = inboard_rail_code(depth)
                    items[hrs_code] += qty * 2
                    items['25MMFLOCOATTUBE1MM'] += qty * (2 if depth in ('30', '36') else 1)
                except (ValueError, IndexError):
                    pass

        elif line.line_type == 'outhang':
            # Description: "Outboard Hanging Rail 915mm"
            # Codes: JWGR915, JWGR1000, JWGR1220
            for length in ['915', '1000', '1220', '1525']:
                if length in line.description:
                    items[f'JWGR{length}'] += qty
                    break

        elif line.line_type == 'beams':
            # size stored as: "tfcv x WIDTH" or "twb x WIDTH"
            raw = (line.size or '').replace('"', '').replace('”', '').strip()
            size_parts = [p.strip() for p in raw.split(' x ')]
            if len(size_parts) == 2:
                btype, w = size_parts
                btype = btype.lower()
                if btype == 'tfcv':
                    items[f'TFCV{w}'] += qty
                elif btype == 'twb':
                    items[f'TWB{w}'] += qty

        elif line.line_type == 'stock' and line.product:
            items[line.product.code] += qty

        elif line.line_type == 'mesh':
            # Use the size field as stock code (MP120X48 etc)
            code = line.size if line.size else 'MP120X48'
            items[code] += qty

        elif line.line_type == 'toptie':
            # Fixings: double the top tie quantity for each fixing
            for fix_code, qty_per in TOP_TIE_FIXINGS.items():
                items[fix_code] += qty * qty_per
            # 19MMRODS: each top tie needs a rod length equal to its size (mm).
            # Parse the length from the description (e.g. "Top Tie 1500"); default 1100.
            import re as _re_tt
            m = _re_tt.search(r'(\d{3,5})', line.description or '')
            tie_len = int(m.group(1)) if m else TOP_TIE_ROD_LENGTH
            total_mm = qty * tie_len
            rods_needed = math.ceil(total_mm / ROD_FULL_LENGTH)
            if rods_needed > 0:
                items['19MMRODS'] += rods_needed
    # Back-to-back fixings
    if back_to_back:
        for code, qty_per in BACK_TO_BACK_KIT.items():
            items[code] += back_to_back * qty_per

    # Mobile base sets — add kit parts
    if mobile_bases:
        for code, qty_per in MOBILE_BASE_KIT.items():
            items[code] += mobile_bases * qty_per

    # Accessories
    for acc in selected_accessories:
        code = acc.code if hasattr(acc, 'code') else acc.get('code','')
        n_uprights = acc.get('uprights', 0) if isinstance(acc, dict) else 0
        if code == 'TTC':
            items['TTC'] += n_uprights
        elif code == 'SMFOOT':
            for fix_code, qty_per in SM_FOOT_FIXINGS.items():
                items[fix_code] += n_uprights * qty_per

    # Wall fixings
    if wall_fixings:
        for fix_code, qty_per in WALL_FIXING_KIT.items():
            items[fix_code] += wall_fixings * qty_per

    return {k: round(v) for k, v in items.items() if v > 0}

# ── Pricing data ──────────────────────────────────────────────────────────────

# Post prices (code -> price) — TP144 removed, no Stock code exists (Jul 2026)
POSTS = {'TP48':5.55,'TP60':6.81,'TP72':8.18,'TP84':9.45,'TP96':10.91,
         'TP108':12.25,'TP120':13.61}
# Connector prices (code -> price)
TPCS  = {'TPC12':1.44,'TPC15':1.61,'TPC18':1.90,'TPC21':2.28,'TPC24':2.28,
          'TPC27':2.81,'TPC30':2.81,'TPC36':3.25}
# Height -> (post_code, n_connectors)
HEIGHT_MAP = {'48':('TP48',2),'60':('TP60',2),'72':('TP72',3),'84':('TP84',3),
              '96':('TP96',4),'108':('TP108',4),'120':('TP120',5)}
# Depth -> connector_code
DEPTH_MAP  = {'12':'TPC12','15':'TPC15','18':'TPC18','21':'TPC21',
              '24':'TPC24','27':'TPC27','30':'TPC30','36':'TPC36'}
# TFCV connector prices (depth -> price)
TFCV_CONN  = {'24':3.50,'30':3.50,'36':4.25,'39.5':4.99,'43.5':5.58,'48':5.58}
# TWB prices (width"xdepth" -> price) - beams only, no deck included
TWB_PRICES = {'36':5.74,'48':7.57,'60':10.38,'66':11.29,'72':12.20}
TFCL_PRICES= {'36':4.58,'39.5':5.39,'48':5.90}

# Inboard hanging: (width, depth) -> price
IN_HANG_WIDTHS = ['24','30','36','39.5','43.5','48']
IN_HANG_DEPTHS = ['12','15','18','21','24','27','30','36']
IN_HANG_RAILS  = {'12':4.0,'15':4.2,'18':4.35,'21':4.65,'24':4.85,'27':5.0,'30':5.3,'36':6.5}
IN_HANG_FOOT   = 1.5



INHANG_TUBE = '25MMFLOCOATTUBE1MM'


def inhang_cost(width, depth):
    """Inboard hanging set cost from Stock cost prices: 2 rail supports (HRS code for the
    depth) + 1 tube (2 tubes for 30" and 36" depths), matching the picking list. No foot.
    Returns (price, missing_codes); a part with no Stock cost counts as 0."""
    from .utils import stock_lookup_by_code, resolve_stock_item, inboard_rail_code
    try:
        depth = str(int(float(depth)))
    except (TypeError, ValueError):
        return 0.0, []
    stock_by_code = stock_lookup_by_code()
    parts = [(inboard_rail_code(depth), 2), (INHANG_TUBE, 2 if depth in ('30', '36') else 1)]
    total, missing = 0.0, []
    for code, n in parts:
        item = resolve_stock_item(code, stock_by_code)
        cost = float(item.cost_price or 0) if item else 0.0
        if cost <= 0 and code not in missing:
            missing.append(code)
        total += cost * n
    return round(total, 2), missing


def calc_in_hang_price(width, depth):
    return inhang_cost(width, depth)[0]

# Outboard hanging
OUT_HANG = {'915mm': 2.93, '1000mm': 2.93, '1220mm': 2.93}
OUT_HANG_CODES = {'915mm': 'JWGR915', '1000mm': 'JWGR1000', '1220mm': 'JWGR1220'}

# Wipe boards (bay depth -> price)
WIPE_BOARDS = {'12':3.2,'15':3.9,'18':4.6,'24':6.1,'27':6.8,'30':7.5,'36':8.8}

# Top tie fixings — per top tie qty (doubled)
TOP_TIE_FIXINGS = {
    'M8X35HEXHD':         2,
    'FIXCCL08':           2,
    'FIX466285T/INSERT':  2,
    'FIX111056/INSERT':   2,
}
TOP_TIE_ROD_LENGTH   = 1100   # mm per top tie
ROD_FULL_LENGTH      = 6450   # mm per 19MMROD length


LOAD_SIGNS = {'Laminated': 3.0, 'Foam A3': 6.0}
MESH_PANEL_PRICES = {
    'MP120X48': 25.0,
    'MP108X48': 23.0,
    'MP96X48':  21.0,
    'MP84X48':  19.0,
    'MP72X48':  17.0,
}
TOP_TIE_PRICE = 3.0

FRAME_HEIGHTS = ['48','60','72','84','96','108','120']
FRAME_DEPTHS  = ['12','15','18','21','24','27','30','36']
TFCV_WIDTHS   = ['24','30','36','39.5','43.5','48']
TWB_WIDTHS    = ['36','48','60','66','72']
SHELF_DEPTHS  = ['12','15','18','21','24','27','30','36']

# Board (chipboard/melamine) Stock codes by (width, depth), from Tasos's
# mapping (Jul 2026). None = not a real Stock item at that size — the
# picking list falls back to a generic NS2 "non-stock, order this" line
# with the size and material spelled out, instead of a code that won't
# exist. Costing/pricing is unaffected either way (still £/sqft x board rate).
BOARD_STOCK_CODES = {
    ('24','12'):   {'chipboard': '24X12',        'melamine': None},
    ('24','15'):   {'chipboard': None,           'melamine': '24X15MFC2SE'},
    ('24','18'):   {'chipboard': None,           'melamine': None},
    ('24','21'):   {'chipboard': None,           'melamine': None},
    ('24','24'):   {'chipboard': '24X24',        'melamine': None},
    ('24','27'):   {'chipboard': None,           'melamine': None},
    ('24','30'):   {'chipboard': None,           'melamine': None},
    ('24','36'):   {'chipboard': None,           'melamine': None},
    ('30','12'):   {'chipboard': '30X12',        'melamine': None},
    ('30','15'):   {'chipboard': None,           'melamine': '30X15MFC2SE'},
    ('30','18'):   {'chipboard': None,           'melamine': None},
    ('30','21'):   {'chipboard': None,           'melamine': None},
    ('30','24'):   {'chipboard': '30X24',        'melamine': None},
    ('30','27'):   {'chipboard': None,           'melamine': None},
    ('30','30'):   {'chipboard': None,           'melamine': None},
    ('30','36'):   {'chipboard': None,           'melamine': None},
    ('36','12'):   {'chipboard': '36X12',        'melamine': '36X12MFC'},
    ('36','15'):   {'chipboard': '36X15',        'melamine': '36X15MFC'},
    ('36','18'):   {'chipboard': '36X18',        'melamine': '36X18MFC'},
    ('36','21'):   {'chipboard': '36X21',        'melamine': None},
    ('36','24'):   {'chipboard': '36X24',        'melamine': '36X24MFC'},
    ('36','27'):   {'chipboard': '36X27',        'melamine': None},
    ('36','30'):   {'chipboard': '36X30',        'melamine': '36X30MFC'},
    ('36','36'):   {'chipboard': '36X36',        'melamine': '36X36MFC2LE'},
    ('39.5','12'): {'chipboard': '39.5X12',      'melamine': '39.5X12MFC/L2SE'},
    ('39.5','15'): {'chipboard': '39.5X15',      'melamine': '39.5X15MFC/L2SE'},
    ('39.5','18'): {'chipboard': '39.5X18',      'melamine': '39.5X18MFC/L2SE'},
    ('39.5','21'): {'chipboard': '39.5X21',      'melamine': None},
    ('39.5','24'): {'chipboard': '39.5X24',      'melamine': '39.5X24MFCL2SEWHITE'},
    ('39.5','27'): {'chipboard': '39.5X27',      'melamine': '39.5X27MFC1SE'},
    ('39.5','30'): {'chipboard': '39.5X30',      'melamine': None},
    ('39.5','36'): {'chipboard': '39.5X36',      'melamine': '39.5X36MFC/2SE'},
    ('43.5','12'): {'chipboard': None,           'melamine': None},
    ('43.5','15'): {'chipboard': None,           'melamine': '43.5X15MFC2SE'},
    ('43.5','18'): {'chipboard': None,           'melamine': None},
    ('43.5','21'): {'chipboard': None,           'melamine': None},
    ('43.5','24'): {'chipboard': None,           'melamine': None},
    ('43.5','27'): {'chipboard': None,           'melamine': None},
    ('43.5','30'): {'chipboard': None,           'melamine': '43.5X30MFC2SE'},
    ('43.5','36'): {'chipboard': None,           'melamine': None},
    ('48','12'):   {'chipboard': '48X12',        'melamine': '48X12MFC/L2SE'},
    ('48','15'):   {'chipboard': '48X15',        'melamine': '48X15MFC/L2SE'},
    ('48','18'):   {'chipboard': '48X18',        'melamine': '48X18MFC2SE'},
    ('48','21'):   {'chipboard': '48X21C',       'melamine': '48X21'},
    ('48','24'):   {'chipboard': '48X24',        'melamine': '48X24MFC2SE'},
    ('48','27'):   {'chipboard': '48X27',        'melamine': '48X27MFC2SE'},
    ('48','30'):   {'chipboard': '48X30',        'melamine': '48X30MFC2SE'},
    ('48','36'):   {'chipboard': '48X36',        'melamine': '48X36MFC'},
    ('60','12'):   {'chipboard': '60X12',        'melamine': None},
    ('60','15'):   {'chipboard': '60X15',        'melamine': '60X15MFCEAR'},
    ('60','18'):   {'chipboard': '60X18',        'melamine': None},
    ('60','21'):   {'chipboard': None,           'melamine': None},
    ('60','24'):   {'chipboard': '60X24',        'melamine': None},
    ('60','27'):   {'chipboard': None,           'melamine': None},
    ('60','30'):   {'chipboard': '60X30',        'melamine': None},
    ('60','36'):   {'chipboard': '60X36',        'melamine': None},
    ('72','12'):   {'chipboard': '72X12',        'melamine': None},
    ('72','15'):   {'chipboard': '72X15',        'melamine': None},
    ('72','18'):   {'chipboard': '72X18',        'melamine': None},
    ('72','21'):   {'chipboard': None,           'melamine': None},
    ('72','24'):   {'chipboard': '72X24',        'melamine': None},
    ('72','27'):   {'chipboard': None,           'melamine': None},
    ('72','30'):   {'chipboard': '72X30',        'melamine': '72X30MFC'},
    ('72','36'):   {'chipboard': '72X36',        'melamine': None},
    # 66" width: TWB beam is stocked (TWB66) but no board size is — every
    # depth falls through to the NS2 non-stock line automatically.
}


def board_stock_code(width, depth, melamine):
    """Real Stock code for a board size/material, or None if not stocked."""
    entry = BOARD_STOCK_CODES.get((width, depth))
    if not entry:
        return None
    return entry['melamine' if melamine else 'chipboard']


def board_material_label(width, depth, melamine, chipboard_18mm_threshold=27):
    """Human label for the material actually used, matching calc_shelf_price's
    own board-rate logic, for the NS2 non-stock description."""
    if melamine:
        return 'Melamine'
    return '18mm Chipboard' if float(depth) >= chipboard_18mm_threshold else 'Chipboard'


import re as _re_ns2
_NS2_KEY_RE = _re_ns2.compile(r'^NS2::([\d.]+)X([\d.]+)(MFC)?$')


def inhang_tube_cuts(lines):
    """Inboard hanging tubes are cut from 1240mm stock tube. Returns
    {cut_length_mm: number_of_tubes} for tubes that need cutting (anything
    other than the full 1240mm). Cut length = width in mm + 20, to nearest 5.
    A 30\" or 36\" depth set uses 2 tubes, others 1."""
    cuts = {}
    for line in lines:
        if line.line_type != 'inhang':
            continue
        parts = (line.description or '').replace('"', '').split('x')
        if len(parts) < 2:
            continue
        try:
            width = float(parts[0].split()[-1])
            depth = str(int(float(parts[-1].strip().split()[0])))
            qty = int(float(line.quantity))
        except (ValueError, IndexError):
            continue
        mm = int(round((width * 25.4 + 20) / 5.0)) * 5
        n = qty * (2 if depth in ('30', '36') else 1)
        if mm != 1240:
            cuts[mm] = cuts.get(mm, 0) + n
    return cuts


def parse_ns2_key(code):
    """If `code` is a synthetic 'NS2::WxD[MFC]' key from generate_picking_reference,
    return (width, depth, description) for the non-stock picking line. Otherwise None."""
    m = _NS2_KEY_RE.match(code or '')
    if not m:
        return None
    width, depth, mfc = m.group(1), m.group(2), bool(m.group(3))
    material = board_material_label(width, depth, mfc)
    description = f'{width}" x {depth}" {material} — board not stocked, order to size'
    return width, depth, description




@_short_price_cache
def trimline_component_prices():
    """Return {code: price} for trimline components. Stock's buying price
    (matched by code, with colour-variant aliases) takes priority; falls back
    to the Price List's own stored value for any code with no Stock match yet."""
    try:
        from .utils import stock_lookup_by_code, resolve_stock_item
        stock_by_code = stock_lookup_by_code()
        result = {}
        for item in PriceListItem.objects.filter(product_line='trimline'):
            stock_item = resolve_stock_item(item.code, stock_by_code)
            result[item.code] = float(stock_item.cost_price) if stock_item else float(item.price)
        return result
    except Exception:
        return {}




def calc_frame_price(height_in, depth_in):
    """Return frame unit cost given height and depth in inches (strings).
    Sources post + connector prices from the editable price list, falling back to defaults."""
    hm = HEIGHT_MAP.get(height_in)
    dc = DEPTH_MAP.get(depth_in)
    if not hm or not dc:
        return 0
    post_code, n = hm
    comp = trimline_component_prices()
    post_price = comp.get(post_code, POSTS.get(post_code, 0))
    conn_price = comp.get(dc, TPCS.get(dc, 0))
    return round(2 * post_price + n * conn_price, 4)




def calc_shelf_price(shelf_type, width_in, depth_in, melamine, chipboard_price, melamine_price, chipboard_18mm_price=None, no_deck=False):
    """Return shelf unit cost.
    Board material rate:
      - no_deck   -> no board cost at all (mesh/FR MDF/steel deck sourced separately)
      - melamine  -> melamine rate
      - chipboard, depth >= 27" -> 18mm chipboard rate
      - chipboard, depth < 27"  -> standard (15mm) chipboard rate
    The beam/connector price always applies — the shelf level itself still
    needs supporting either way, only the board is what's being skipped.
    """
    w, d = float(width_in), float(depth_in)
    sqft = (w * d) / 144
    if no_deck:
        mat_price = 0
    elif melamine:
        mat_price = melamine_price
    elif d >= 27 and chipboard_18mm_price is not None:
        mat_price = chipboard_18mm_price
    else:
        mat_price = chipboard_price
    comp = trimline_component_prices()

    if shelf_type == 'tfcv':
        conn_price = comp.get(f'TFCV{width_in}', TFCV_CONN.get(width_in, 0))
        return round(sqft * mat_price + conn_price, 4)
    elif shelf_type == 'twb':
        beam_price = comp.get(f'TWB{width_in}', TWB_PRICES.get(width_in, 0))
        return round(sqft * mat_price + beam_price, 4)
    return 0


# ── Costing views ─────────────────────────────────────────────────────────────



