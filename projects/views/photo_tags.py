"""Photo categories (filters), the Bulk Photos folder and the settings page for the category lists."""
import os
import re
import tempfile
import zipfile

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from django.db.models import Count
from ..models import BulkPhoto, PhotoCategory, PhotoGroup, ReportPhoto
from .utils import check_upload

RESERVED_KEYS = {'q', 'page', 'part', 'ids', 'type'}
IMAGE_EXTENSIONS = {'jpg', 'jpeg', 'png', 'gif', 'webp', 'heic', 'heif', 'bmp', 'tif', 'tiff'}
PAGE_SIZE = 60
ZIP_PART_BYTES = 250 * 1024 * 1024


# ── Category data used by every photo page ───────────────────────────────────────

def groups():
    """[(key, label, is_type)] in display order: Type first, then the other filters."""
    rows = list(PhotoGroup.objects.all())
    rows.sort(key=lambda g: (not g.is_type, g.sort_order, g.pk))
    return [(g.key, g.label, g.is_type) for g in rows]


def tag_data():
    """The choices as plain data for the pages' scripts: types, and options with the types they apply to."""
    gs = groups()
    cats = list(PhotoCategory.objects.prefetch_related('types'))
    type_keys = {k for k, _, is_type in gs if is_type}
    types = [{'id': c.pk, 'name': c.name} for c in cats if c.dimension in type_keys]
    sub_keys = [k for k, _, is_type in gs if not is_type]
    options = [
        {'id': c.pk, 'name': c.name, 'dim': c.dimension, 'types': [t.pk for t in c.types.all()]}
        for c in cats if c.dimension in sub_keys
    ]
    labels = {k: label for k, label, is_type in gs}
    return {
        'dims': [{'key': k, 'label': labels[k]} for k in sub_keys],
        'type_label': next((label for k, label, is_type in gs if is_type), 'Type'),
        'types': types, 'options': options,
    }


def selected_filters(params):
    """{'type': 3, 'colour': 7, ...} from ?type=&colour=... (only ids that exist)."""
    sel = {}
    for key, _, _ in groups():
        v = params.get(key, '')
        if str(v).isdigit():
            sel[key] = int(v)
    if sel:
        valid = set(PhotoCategory.objects.filter(pk__in=sel.values()).values_list('pk', flat=True))
        sel = {k: v for k, v in sel.items() if v in valid}
    return sel


def filter_photos(qs, sel):
    for pk in sel.values():
        qs = qs.filter(categories__pk=pk)      # one join per filter = every chosen filter must match
    return qs.distinct() if sel else qs


def tag_lines(photos):
    """Attach .tag_text (e.g. 'Trimline · Blue · Chipboard') and .tag_ids to each photo."""
    order = {k: i for i, (k, _, _) in enumerate(groups())}
    for p in photos:
        cats = sorted(p.categories.all(), key=lambda c: (order.get(c.dimension, 99), c.sort_order))
        p.tag_text = ' · '.join(c.name for c in cats)
        p.tag_ids = ','.join(str(c.pk) for c in cats)
    return photos


def common_tag_ids(photo_qs):
    """Tag ids that EVERY photo in the queryset has."""
    pks = list(photo_qs.values_list('pk', flat=True))
    if not pks:
        return []
    through = photo_qs.model.categories.through
    fk = [f.name for f in through._meta.fields if f.is_relation and f.related_model is photo_qs.model][0]
    rows = through.objects.filter(**{f'{fk}__in': pks}).values('photocategory_id').annotate(n=Count('id')).filter(n=len(pks))
    return sorted(r['photocategory_id'] for r in rows)


def apply_sync(photos, ticked, initial):
    """Checklist semantics: add what is ticked; remove what was pre-ticked (shared by all) and is now unticked."""
    add = list(PhotoCategory.objects.filter(pk__in=ticked))
    drop = list(PhotoCategory.objects.filter(pk__in=set(initial) - set(ticked)))
    n = 0
    with transaction.atomic():
        for p in photos:
            if add:
                p.categories.add(*add)
            if drop:
                p.categories.remove(*drop)
            n += 1
    return n


def apply_categories(photos, mode, ids, initial=None):
    """mode: add | remove | replace | sync. photos: iterable of ReportPhoto/BulkPhoto."""
    if mode == 'sync':
        return apply_sync(photos, ids, initial or [])
    cats = list(PhotoCategory.objects.filter(pk__in=ids))
    if mode in ('add', 'remove') and not cats:
        return 0
    n = 0
    with transaction.atomic():
        for p in photos:
            if mode == 'add':
                p.categories.add(*cats)
            elif mode == 'remove':
                p.categories.remove(*cats)
            else:
                p.categories.set(cats)
            n += 1
    return n


def parse_ids(values):
    out = []
    for v in values:
        if str(v).isdigit():
            out.append(int(v))
    return out


# ── Bulk Photos folder ───────────────────────────────────────────────────────────

KINDS = {
    'bulk':    {'title': 'Bulk Photos',    'icon': '📦', 'base': '/bulk-photos/'},
    'various': {'title': 'Various photos', 'icon': '🖼', 'base': '/various-photos/'},
}


def page_links(page, pages):
    """[1, None, 4, 5, 6, None, 20] - None is an ellipsis."""
    keep = sorted({1, pages} | {n for n in range(page - 2, page + 3) if 1 <= n <= pages})
    out, prev = [], 0
    for n in keep:
        if prev and n - prev > 1:
            out.append(None)
        out.append(n)
        prev = n
    return out


def _bulk_qs(kind='bulk'):
    return BulkPhoto.objects.filter(kind=kind).defer('file_data').prefetch_related('categories')


@login_required
def bulk_photos(request, kind='bulk'):
    info = KINDS[kind]
    sel = selected_filters(request.GET)
    qs = filter_photos(_bulk_qs(kind), sel).order_by('folder', 'file_original_name', 'pk')
    total_all = BulkPhoto.objects.filter(kind=kind).count()
    total = qs.count()
    try:
        page = max(1, int(request.GET.get('page', 1)))
    except ValueError:
        page = 1
    photos = tag_lines(list(qs[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]))
    pages = max(1, -(-total // PAGE_SIZE))
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'projects/photo_library_project.html', {
        'is_bulk': True, 'kind': kind, 'kind_title': info['title'], 'kind_icon': info['icon'], 'base_url': info['base'],
        'page_title': info['title'],
        'page_links': page_links(page, pages),
        'folder_tag_ids': ','.join(str(i) for i in common_tag_ids(BulkPhoto.objects.filter(kind=kind))),
        'photos': photos, 'sel': sel, 'tag_data': tag_data(),
        'total': total, 'total_all': total_all, 'page': page, 'pages': pages,
        'has_prev': page > 1, 'has_next': page < pages,
        'qs_keep': params.urlencode(),
        'bulk_url': info['base'] + 'action/',
    })


@login_required
@require_POST
def bulk_photo_upload(request, kind='bulk'):
    """One photo per request (the page sends a whole folder one file at a time)."""
    f = request.FILES.get('photo')
    if not f:
        return JsonResponse({'ok': False, 'error': 'No file'}, status=400)
    name = os.path.basename(f.name or '') or 'photo'
    ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    mime = (f.content_type or '').lower()
    if ext not in IMAGE_EXTENSIONS and not mime.startswith('image/'):
        return JsonResponse({'ok': False, 'skipped': True, 'error': 'Not a photo - skipped'})
    err = check_upload(f, 'photo')
    if err:
        return JsonResponse({'ok': False, 'error': err})
    folder = (request.POST.get('folder') or '').strip().strip('/\\')[:500]
    if BulkPhoto.objects.filter(kind=kind, folder=folder, file_original_name=name[:200], file_size=f.size).exists():
        return JsonResponse({'ok': True, 'duplicate': True})       # already uploaded (e.g. a resumed upload)
    BulkPhoto.objects.create(
        file_data=f.read(), file_mime=mime or 'image/jpeg', file_original_name=name[:200],
        folder=folder, file_size=f.size, uploaded_by=request.user, kind=kind,
    )
    return JsonResponse({'ok': True})


@login_required
def bulk_photo_file(request, pk):
    photo = get_object_or_404(BulkPhoto, pk=pk)
    if not photo.file_data:
        return HttpResponse('Not found', status=404)
    resp = HttpResponse(bytes(photo.file_data), content_type=photo.file_mime or 'image/jpeg')
    resp['Content-Disposition'] = f'inline; filename="{photo.file_original_name or "photo.jpg"}"'
    resp['Cache-Control'] = 'private, max-age=86400'
    return resp


@login_required
def bulk_photo_thumb(request, pk):
    from .photos import _thumbnail_response
    try:
        size = max(60, min(int(request.GET.get('s', 400)), 1600))
    except ValueError:
        size = 400
    photo = get_object_or_404(BulkPhoto, pk=pk)
    if not photo.file_data:
        return HttpResponse('Not found', status=404)
    return _thumbnail_response(bytes(photo.file_data), photo.file_mime, size)


def _safe_zip_path(folder, name, used, fallback):
    parts = [re.sub(r'[^A-Za-z0-9._ -]+', '_', seg).strip() or '_' for seg in re.split(r'[\\/]+', folder or '') if seg]
    base = os.path.basename(name or '') or fallback
    stem, ext = os.path.splitext(base)
    path = '/'.join(parts + [base])
    i = 1
    while path.lower() in used:
        i += 1
        path = '/'.join(parts + [f'{stem} ({i}){ext}'])
    used.add(path.lower())
    return path


def _zip_bulk(photo_ids, zip_name):
    tmp = tempfile.TemporaryFile()
    used = set()
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_STORED, allowZip64=True) as zf:
        for pk in photo_ids:                       # one photo in memory at a time
            p = BulkPhoto.objects.filter(pk=pk).only('file_data', 'file_original_name', 'folder').first()
            if p and p.file_data:
                zf.writestr(_safe_zip_path(p.folder, p.file_original_name, used, f'photo-{p.pk}.jpg'), bytes(p.file_data))
    tmp.seek(0)
    safe = re.sub(r'[^A-Za-z0-9._ -]+', '_', zip_name).strip() or 'photos'
    return FileResponse(tmp, as_attachment=True, filename=f'{safe}.zip', content_type='application/zip')


def _zip_parts(kind='bulk'):
    """Split every photo of this folder into download parts of about 250 MB so no single request runs long."""
    parts, cur, size = [], [], 0
    for pk, sz in BulkPhoto.objects.filter(kind=kind).order_by('folder', 'file_original_name', 'pk').values_list('pk', 'file_size'):
        if cur and size + sz > ZIP_PART_BYTES:
            parts.append((cur, size)); cur, size = [], 0
        cur.append(pk); size += sz
    if cur:
        parts.append((cur, size))
    return parts


@login_required
def bulk_photos_parts(request, kind='bulk'):
    parts = _zip_parts(kind)
    return JsonResponse({'parts': [{'n': i + 1, 'count': len(ids), 'mb': round(sz / 1048576)} for i, (ids, sz) in enumerate(parts)]})


@login_required
def bulk_photos_zip(request, kind='bulk'):
    parts = _zip_parts(kind)
    try:
        n = int(request.GET.get('part', 1))
    except ValueError:
        n = 1
    if not parts or not (1 <= n <= len(parts)):
        return HttpResponse('Nothing to download', status=404)
    label = f"{KINDS[kind]['title']} - part {n} of {len(parts)}"
    return _zip_bulk(parts[n - 1][0], label)


@login_required
@require_POST
def bulk_photos_action(request, kind='bulk'):
    """download | delete | categorise | categorise_all for Bulk Photos / Various photos."""
    action = request.POST.get('action', '')
    if action == 'categorise_all':
        n = apply_categories(BulkPhoto.objects.filter(kind=kind), request.POST.get('mode', 'sync'),
                             parse_ids(request.POST.getlist('cats')), parse_ids(request.POST.getlist('initial')))
        return JsonResponse({'ok': True, 'count': n})
    ids = parse_ids(request.POST.getlist('ids'))
    qs = BulkPhoto.objects.filter(pk__in=ids, kind=kind)
    if action == 'delete' and kind == 'various' and not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Only superusers can delete from Various photos'}, status=403)
    if not ids or not qs.exists():
        return JsonResponse({'ok': False, 'error': 'No photos selected'}, status=400)
    if action == 'download':
        order = list(qs.order_by('folder', 'file_original_name', 'pk').values_list('pk', flat=True))
        return _zip_bulk(order, 'Bulk photos selected')
    if action == 'delete':
        n = qs.count()
        qs.delete()
        return JsonResponse({'ok': True, 'count': n})
    if action == 'categorise':
        mode = request.POST.get('mode', 'add')
        if mode not in ('add', 'remove', 'replace', 'sync'):
            return JsonResponse({'ok': False, 'error': 'Bad mode'}, status=400)
        n = apply_categories(qs, mode, parse_ids(request.POST.getlist('cats')), parse_ids(request.POST.getlist('initial')))
        return JsonResponse({'ok': True, 'count': n})
    return JsonResponse({'ok': False, 'error': 'Unknown action'}, status=400)


# ── Settings page (superusers) ───────────────────────────────────────────────────

def _unique_key(label):
    import re as _re
    base = 'x_' + (_re.sub(r'[^a-z0-9]+', '_', label.lower()).strip('_')[:14] or 'cat')
    key, i = base, 1
    while key in RESERVED_KEYS or PhotoGroup.objects.filter(key=key).exists():
        i += 1
        key = f'{base}{i}'
    return key


@login_required
def photo_categories_settings(request):
    if not request.user.is_superuser:
        return redirect('photo_library')
    cats = list(PhotoCategory.objects.prefetch_related('types'))
    gs = list(PhotoGroup.objects.all())
    gs.sort(key=lambda g: (not g.is_type, g.sort_order, g.pk))
    type_keys = {g.key for g in gs if g.is_type}
    types = [c for c in cats if c.dimension in type_keys]
    out = []
    for g in gs:
        rows = [c for c in cats if c.dimension == g.key]
        for r in rows:
            r.type_ids = {t.pk for t in r.types.all()}
        out.append({'group': g, 'key': g.key, 'label': g.label, 'is_type': g.is_type, 'rows': rows})
    return render(request, 'projects/photo_categories.html', {'groups': out, 'types': types})


def _move_in_list(lst, pk, direction):
    i = next((n for n, o in enumerate(lst) if o.pk == pk), None)
    if i is None:
        return
    j = i - 1 if direction == 'up' else i + 1
    if 0 <= j < len(lst):
        lst[i], lst[j] = lst[j], lst[i]


@login_required
@require_POST
def photo_categories_save(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Superusers only'}, status=403)
    action = request.POST.get('action', '')
    name = (request.POST.get('name') or '').strip()[:100]

    # ── whole categories (filters) ──
    if action == 'add_group':
        label = name[:60]
        if not label:
            return JsonResponse({'ok': False, 'error': 'Give the category a name'}, status=400)
        if PhotoGroup.objects.filter(label__iexact=label).exists():
            return JsonResponse({'ok': False, 'error': 'That category already exists'}, status=400)
        nxt = (PhotoGroup.objects.order_by('-sort_order').values_list('sort_order', flat=True).first() or 0) + 1
        PhotoGroup.objects.create(key=_unique_key(label), label=label, sort_order=nxt)
        return JsonResponse({'ok': True})
    if action == 'move_group':
        g = get_object_or_404(PhotoGroup, key=request.POST.get('key', ''))
        if g.is_type:
            return JsonResponse({'ok': False, 'error': 'The main category stays first'}, status=400)
        lst = list(PhotoGroup.objects.filter(is_type=False).order_by('sort_order', 'pk'))
        _move_in_list(lst, g.pk, request.POST.get('direction'))
        for i, o in enumerate(lst, 1):
            if o.sort_order != i:
                o.sort_order = i
                o.save(update_fields=['sort_order'])
        return JsonResponse({'ok': True})
    if action == 'move':
        c = get_object_or_404(PhotoCategory, pk=request.POST.get('id'))
        lst = list(PhotoCategory.objects.filter(dimension=c.dimension).order_by('sort_order', 'name', 'pk'))
        _move_in_list(lst, c.pk, request.POST.get('direction'))
        for i, o in enumerate(lst, 1):
            if o.sort_order != i:
                o.sort_order = i
                o.save(update_fields=['sort_order'])
        return JsonResponse({'ok': True})
    if action in ('save_group', 'delete_group'):
        g = get_object_or_404(PhotoGroup, key=request.POST.get('key', ''))
        if action == 'delete_group':
            if g.is_type:
                return JsonResponse({'ok': False, 'error': 'The main category cannot be deleted'}, status=400)
            PhotoCategory.objects.filter(dimension=g.key).delete()
            g.delete()
            return JsonResponse({'ok': True})
        label = name[:60]
        if not label:
            return JsonResponse({'ok': False, 'error': 'Give the category a name'}, status=400)
        if PhotoGroup.objects.filter(label__iexact=label).exclude(pk=g.pk).exists():
            return JsonResponse({'ok': False, 'error': 'That category already exists'}, status=400)
        g.label = label
        g.save()
        return JsonResponse({'ok': True})

    # ── choices inside a category ──
    if action == 'add':
        g = PhotoGroup.objects.filter(key=request.POST.get('dimension', '')).first()
        if not g or not name:
            return JsonResponse({'ok': False, 'error': 'Give it a name'}, status=400)
        if PhotoCategory.objects.filter(dimension=g.key, name__iexact=name).exists():
            return JsonResponse({'ok': False, 'error': 'That choice already exists'}, status=400)
        nxt = (PhotoCategory.objects.filter(dimension=g.key).order_by('-sort_order').values_list('sort_order', flat=True).first() or 0) + 1
        c = PhotoCategory.objects.create(dimension=g.key, name=name, sort_order=nxt)
        if not g.is_type:
            c.types.set(PhotoCategory.objects.filter(pk__in=parse_ids(request.POST.getlist('types')), dimension='type'))
        return JsonResponse({'ok': True})
    c = get_object_or_404(PhotoCategory, pk=request.POST.get('id'))
    if action == 'delete':
        c.delete()
        return JsonResponse({'ok': True})
    if action == 'save':
        if not name:
            return JsonResponse({'ok': False, 'error': 'Give it a name'}, status=400)
        if PhotoCategory.objects.filter(dimension=c.dimension, name__iexact=name).exclude(pk=c.pk).exists():
            return JsonResponse({'ok': False, 'error': 'That choice already exists'}, status=400)
        c.name = name
        c.save(update_fields=['name'])
        if c.dimension != 'type':
            c.types.set(PhotoCategory.objects.filter(pk__in=parse_ids(request.POST.getlist('types')), dimension='type'))
        return JsonResponse({'ok': True})
    return JsonResponse({'ok': False, 'error': 'Unknown action'}, status=400)
