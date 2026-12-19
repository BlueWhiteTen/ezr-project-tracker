import math
import random
from django.utils import timezone
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import JsonResponse, HttpResponse
from django.db.models import Q, F as models_F, Count, Prefetch
from django.views.decorators.http import require_POST
from datetime import date, timedelta
import json

from ..models import Project, ProjectLog, Customer, Comment, Message, Notification, TeamMessage, StaffProfile, LeaveRequest, InstallationReport, ReportPhoto, SatisfactionNote, CustomerProfile, ProjectDocument, Product, PickingList, PickingListItem, PickingTemplate, PickingTemplateItem, MaterialPrice, ProjectCost, ProjectCostLine, UprightAccessory, AccessoryOverride, Reminder, FittingCrew, Supplier, PurchaseOrder, PurchaseOrderLine, StockMovement, FittingNote, ProjectQuote, PriceListItem, QuotePhoto, QuoteAttachedPhoto, ProformaInvoice, DeliveryPhase, ProjectPresence, SurveyPhoto
from ..forms import RegisterForm, ProjectForm
from .utils import check_upload
from ..models import BulkPhoto
from .install_checklist_views import checklist_context
from .photo_tags import page_links, common_tag_ids, tag_data, selected_filters, filter_photos, tag_lines, apply_categories, parse_ids, groups as tag_groups


# ── Auth ──────────────────────────────────────────────────────────────────────

from django.contrib.auth.views import (
    PasswordResetView, PasswordResetDoneView,
    PasswordResetConfirmView, PasswordResetCompleteView,
)

@login_required
def install_report(request, pk):
    project = get_object_or_404(Project, pk=pk)
    report, _ = InstallationReport.objects.get_or_create(
        project=project,
        defaults={'created_by': request.user}
    )

    if request.method == 'POST':
        report.notes          = request.POST.get('notes', '').strip()
        report.issues         = request.POST.get('issues', '').strip()
        report.job_tasks      = request.POST.get('job_tasks', '').strip()
        report.fitting_crew        = request.POST.get('fitting_crew', '').strip()
        report.fitting_crew_phone  = request.POST.get('fitting_crew_phone', '').strip()
        report.site_contact   = request.POST.get('site_contact', '').strip()
        report.contact_number = request.POST.get('contact_number', '').strip()
        sc = request.POST.get('site_cleared', '')
        report.site_cleared = True if sc == 'yes' else (False if sc == 'no' else None)
        report.site_cleared_notes = request.POST.get('site_cleared_notes', '').strip()
        wc = request.POST.get('work_completed', '')
        report.work_completed = True if wc == 'yes' else (False if wc == 'no' else None)
        report.work_completed_notes = request.POST.get('work_completed_notes', '').strip()
        rv = request.POST.get('return_visit_required', '')
        report.return_visit_required = True if rv == 'yes' else (False if rv == 'no' else None)
        report.save()
        if request.POST.get('rams_present'):
            project.rams_required = 'rams_required' in request.POST
            project.rams_sent = 'rams_sent' in request.POST
            project.save(update_fields=['rams_required', 'rams_sent'])

        # Handle photo uploads
        for photo in request.FILES.getlist('photos'):
            err = check_upload(photo, 'photo')
            if err:
                messages.error(request, err)
                continue
            ReportPhoto.objects.create(
                report=report,
                file_data=photo.read(),
                file_mime=photo.content_type or '',
                file_original_name=photo.name,
                caption=request.POST.get('photo_caption', ''),
            )

        # Handle satisfaction note upload (PDF or photo)
        f = request.FILES.get('satisfaction_note')
        if f:
            err = check_upload(f, 'photo')
            if err:
                messages.error(request, err)
            else:
                SatisfactionNote.objects.create(
                    report=report,
                    file_data=f.read(),
                    file_mime=f.content_type or '',
                    file_original_name=f.name,
                    caption=request.POST.get('sat_caption', '')
                )
        messages.success(request, 'Report saved.')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept',''):
            return JsonResponse({'ok': True})
        return redirect('install_report', pk=pk)

    return render(request, 'projects/install_report.html', {
        'project': project, 'report': report,
        'photos': report.photos.defer('file_data'),
        'satisfaction_notes': report.satisfaction_notes.all(),
        'project_pk': project.pk,
        'fitting_crews': FittingCrew.objects.all(),
        **checklist_context(request, project),
    })




@login_required
@require_POST
def delete_report_photo(request, pk):
    photo = get_object_or_404(ReportPhoto, pk=pk)
    if photo.image:
        photo.image.delete()
    photo.delete()
    return JsonResponse({'ok': True})




@login_required
@require_POST
def delete_satisfaction_note(request, pk):
    note = get_object_or_404(SatisfactionNote, pk=pk)
    if note.file:
        note.file.delete()
    note.delete()
    return JsonResponse({'ok': True})




@login_required
@require_POST
def report_photo_upload(request, pk):
    """Instant AJAX upload of as-built photos to a project's install report."""
    project = get_object_or_404(Project, pk=pk)
    report, _ = InstallationReport.objects.get_or_create(project=project)
    created = []
    for photo in request.FILES.getlist('photos'):
        err = check_upload(photo, 'photo')
        if err:
            return JsonResponse({'ok': False, 'error': err}, status=400)
        p = ReportPhoto.objects.create(
            report=report,
            file_data=photo.read(),
            file_mime=photo.content_type or '',
            file_original_name=photo.name,
            caption=request.POST.get('photo_caption', ''),
        )
        created.append({'pk': p.pk, 'url': f'/report/photo/{p.pk}/file/', 'thumb': f'/report/photo/{p.pk}/thumb/', 'date': timezone.localtime(p.uploaded_at).strftime('%-d %b %Y')})
    return JsonResponse({'ok': True, 'photos': created})




@login_required
@require_POST
def report_sat_upload(request, pk):
    """Instant AJAX upload of a satisfaction note (PDF or image)."""
    project = get_object_or_404(Project, pk=pk)
    report, _ = InstallationReport.objects.get_or_create(project=project)
    f = request.FILES.get('satisfaction_note')
    if not f:
        return JsonResponse({'error': 'No file'}, status=400)
    err = check_upload(f, 'photo')
    if err:
        return JsonResponse({'error': err}, status=400)
    note = SatisfactionNote.objects.create(
        report=report,
        file_data=f.read(),
        file_mime=f.content_type or '',
        file_original_name=f.name,
        caption=request.POST.get('sat_caption', ''),
    )
    return JsonResponse({'ok': True, 'pk': note.pk, 'name': note.file_original_name,
                         'url': f'/report/sat/{note.pk}/file/'})




def _thumbnail_response(data, mime, size):
    """Small JPEG preview of an image blob (so galleries don't download full-size photos).
    Falls back to the original bytes if it can't be decoded."""
    import io
    try:
        from PIL import Image, ImageOps
        img = Image.open(io.BytesIO(data))
        try:
            img.draft('RGB', (size * 2, size * 2))     # JPEGs: decode at reduced size (much faster)
        except Exception:
            pass
        img = ImageOps.exif_transpose(img)
        img.thumbnail((size, size))
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')
        buf = io.BytesIO()
        img.save(buf, 'JPEG', quality=78, optimize=True)
        resp = HttpResponse(buf.getvalue(), content_type='image/jpeg')
    except Exception:
        resp = HttpResponse(data, content_type=mime or 'image/jpeg')
    resp['Cache-Control'] = 'private, max-age=604800'
    return resp


@login_required
def report_photo_file(request, pk):
    from django.http import HttpResponse, FileResponse
    photo = get_object_or_404(ReportPhoto, pk=pk)
    if photo.file_data:
        resp = HttpResponse(bytes(photo.file_data), content_type=photo.file_mime or 'image/jpeg')
        resp['Content-Disposition'] = f'inline; filename="{photo.file_original_name or "photo.jpg"}"'
        resp['Cache-Control'] = 'private, max-age=86400'
        return resp
    if photo.image:
        return FileResponse(photo.image.open(), content_type='image/jpeg')
    return HttpResponse('Not found', status=404)


@login_required
def report_photo_thumb(request, pk):
    """Small preview used by the photo library, installation report grid and homepage slideshow."""
    try:
        size = max(60, min(int(request.GET.get('s', 400)), 1600))
    except ValueError:
        size = 400
    photo = get_object_or_404(ReportPhoto, pk=pk)
    if photo.file_data:
        return _thumbnail_response(bytes(photo.file_data), photo.file_mime, size)
    return report_photo_file(request, pk)


@login_required
def survey_photo_thumb(request, pk):
    photo = get_object_or_404(SurveyPhoto, pk=pk)
    if not photo.file_data or photo.is_video:
        return HttpResponse('Not found', status=404)
    return _thumbnail_response(bytes(photo.file_data), photo.file_mime, 300)




@login_required
def survey_photos(request, pk):
    """List (GET) or bulk-upload (POST) survey photos/videos for a project."""
    project = get_object_or_404(Project, pk=pk)
    if request.method == 'POST':
        created = []
        for f in request.FILES.getlist('survey_photos'):
            err = check_upload(f, 'photo')
            if err:
                return JsonResponse({'ok': False, 'error': err}, status=400)
            data, mime, name = f.read(), f.content_type or '', f.name
            if mime.startswith('image/') and mime not in ('image/gif', 'image/svg+xml'):
                # Safety net for older browsers: shrink big photos on the server too (max 1600px, JPEG)
                try:
                    import io
                    from PIL import Image, ImageOps
                    img = Image.open(io.BytesIO(data))
                    if max(img.size) > 1600 or len(data) > 900 * 1024:
                        img = ImageOps.exif_transpose(img)
                        img = img.convert('RGB')
                        img.thumbnail((1600, 1600))
                        out = io.BytesIO()
                        img.save(out, 'JPEG', quality=78, optimize=True)
                        if len(out.getvalue()) < len(data):
                            data, mime = out.getvalue(), 'image/jpeg'
                            if name and not name.lower().endswith(('.jpg', '.jpeg')):
                                name = name.rsplit('.', 1)[0] + '.jpg'
                except Exception:
                    pass
            p = SurveyPhoto.objects.create(
                project=project,
                file_data=data,
                file_mime=mime,
                file_original_name=name,
                uploaded_by=request.user,
            )
            created.append({'pk': p.pk, 'url': f'/survey-photo/{p.pk}/file/', 'thumb': f'/survey-photo/{p.pk}/thumb/', 'is_video': p.is_video, 'name': p.file_original_name, 'date': timezone.localtime(p.uploaded_at).strftime('%-d %b %Y')})
        return JsonResponse({'ok': True, 'photos': created})

    photos = project.survey_photos.defer('file_data').select_related('uploaded_by')
    return JsonResponse([{
        'pk': p.pk,
        'url': f'/survey-photo/{p.pk}/file/',
        'thumb': f'/survey-photo/{p.pk}/thumb/',
        'is_video': p.is_video,
        'name': p.file_original_name,
        'date': timezone.localtime(p.uploaded_at).strftime('%-d %b %Y'),
        'uploaded_by': p.uploaded_by.get_full_name() if p.uploaded_by and p.uploaded_by.get_full_name() else (p.uploaded_by.username if p.uploaded_by else ''),
    } for p in photos], safe=False)


@login_required
def survey_photo_file(request, pk):
    from django.http import HttpResponse
    photo = get_object_or_404(SurveyPhoto, pk=pk)
    resp = HttpResponse(bytes(photo.file_data or b''), content_type=photo.file_mime or 'application/octet-stream')
    resp['Content-Disposition'] = f'inline; filename="{photo.file_original_name or "file"}"'
    resp['Cache-Control'] = 'private, max-age=86400'
    return resp


@login_required
@require_POST
def survey_photo_delete(request, pk):
    photo = get_object_or_404(SurveyPhoto, pk=pk)
    photo.delete()
    return JsonResponse({'ok': True})


@login_required
def photo_library(request):
    """Library of installed-project photos, grouped into one 'folder' per project.
    With any category filter chosen it shows the matching photos instead (from every project
    and from the Bulk Photos folder)."""
    q = request.GET.get('q', '').strip()
    sel = selected_filters(request.GET)
    quote_photo_count = QuotePhoto.objects.count()
    ctx = {'query': q, 'quote_photo_count': quote_photo_count, 'sel': sel, 'tag_data': tag_data(),
           'bulk_count': BulkPhoto.objects.filter(kind='bulk').count(),
           'various_count': BulkPhoto.objects.filter(kind='various').count()}

    if sel:
        LIMIT = 300
        rp = ReportPhoto.objects.defer('file_data').select_related('report__project').prefetch_related('categories')
        if q:
            rp = rp.filter(
                Q(report__project__project_name__icontains=q) | Q(report__project__customer__icontains=q) |
                Q(report__project__location__icontains=q)
            )
        rp = filter_photos(rp, sel).order_by('-uploaded_at', '-pk')
        bp = filter_photos(BulkPhoto.objects.defer('file_data').prefetch_related('categories'), sel).order_by('-uploaded_at', '-pk')
        if q:
            bp = bp.filter(Q(file_original_name__icontains=q) | Q(folder__icontains=q))
        rp_total, bp_total = rp.count(), bp.count()
        rows = []
        for p in tag_lines(list(rp[:LIMIT])):
            proj = p.report.project
            rows.append({'photo': p, 'label': proj.project_name or proj.customer or f'Project {proj.pk}', 'sub': proj.customer or '',
                         'link': f'/photo-library/{proj.pk}/'})
        for p in tag_lines(list(bp[:LIMIT])):
            rows.append({'photo': p, 'label': 'Various photos' if p.kind == 'various' else 'Bulk Photos', 'sub': p.folder,
                         'link': '/various-photos/' if p.kind == 'various' else '/bulk-photos/'})
        ctx.update({'results': rows, 'result_total': rp_total + bp_total, 'result_shown': len(rows),
                    'limit': LIMIT})
        return render(request, 'projects/photo_library.html', ctx)

    reports = (InstallationReport.objects
               .filter(photos__isnull=False)
               .select_related('project')
               .prefetch_related(Prefetch('photos', queryset=ReportPhoto.objects.defer('file_data').prefetch_related('categories')))
               .distinct()
               .order_by('-updated_at'))
    if q:
        reports = reports.filter(
            Q(project__project_name__icontains=q) | Q(project__customer__icontains=q) |
            Q(project__location__icontains=q)
        )
    folders = []
    for r in reports:
        photos = list(r.photos.all())
        if not photos:
            continue
        latest_upload = max(p.uploaded_at for p in photos)
        # the tags every photo in the folder has (shown on the card)
        common = set.intersection(*[{c.pk for c in p.categories.all()} for p in photos])
        by_pk = {c.pk: c for p in photos for c in p.categories.all()}
        order = {k: i for i, (k, _, _) in enumerate(tag_groups())}
        common_cats = sorted((by_pk[i] for i in common), key=lambda c: (order.get(c.dimension, 99), c.sort_order))
        folders.append({
            'project': r.project,
            'cover': photos[0],
            'count': len(photos),
            'updated_at': latest_upload,
            'tag_text': ' · '.join(c.name for c in common_cats),
            'common_ids': ','.join(str(c.pk) for c in common_cats),
        })
    folders.sort(key=lambda f: _natural_key(f['project'].project_name))
    # 40 project folders per page
    FOLDERS_PER_PAGE = 40
    total_folders = len(folders)
    pages = max(1, -(-total_folders // FOLDERS_PER_PAGE))
    try:
        page = min(pages, max(1, int(request.GET.get('page', 1))))
    except ValueError:
        page = 1
    folders = folders[(page - 1) * FOLDERS_PER_PAGE: page * FOLDERS_PER_PAGE]
    keep = request.GET.copy(); keep.pop('page', None)
    ctx.update({'page': page, 'pages': pages, 'page_links': page_links(page, pages), 'has_prev': page > 1,
                'has_next': page < pages, 'qs_keep': keep.urlencode(), 'total_folders': total_folders})
    ctx['folders'] = folders
    return render(request, 'projects/photo_library.html', ctx)


def _natural_key(text):
    """Case-insensitive 'natural' sort key so IMG_2 comes before IMG_10."""
    import re
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', text or '')]


def _photo_sort_key(p):
    return (_natural_key(p.file_original_name or p.caption or ''), p.pk)


@login_required
def photo_library_project(request, pk):
    """All install-report photos for a single project, sorted by file name A-Z."""
    project = get_object_or_404(Project, pk=pk)
    report = get_object_or_404(InstallationReport, project=project)
    sel = selected_filters(request.GET)
    qs = filter_photos(report.photos.defer('file_data').prefetch_related('categories'), sel)
    photos = tag_lines(sorted(qs, key=_photo_sort_key))
    return render(request, 'projects/photo_library_project.html', {
        'project': project, 'photos': photos, 'sel': sel, 'tag_data': tag_data(),
        'is_bulk': False, 'page_title': project.project_name,
        'bulk_url': f'/photo-library/{project.pk}/bulk/',
        'total': len(photos), 'total_all': report.photos.count(),
        'folder_tag_ids': ','.join(str(i) for i in common_tag_ids(report.photos.all())),
    })


@login_required
def photo_library_latest(request):
    """Most recently uploaded as-built photos across all projects, newest first."""
    try:
        n = max(20, min(int(request.GET.get('n', 100)), 1000))
    except ValueError:
        n = 100
    total = ReportPhoto.objects.count()
    photos = list(ReportPhoto.objects.defer('file_data')
                  .select_related('report__project')
                  .order_by('-uploaded_at', '-pk')[:n])
    return render(request, 'projects/photo_library_latest.html', {
        'photos': photos, 'n': n, 'more': total > n, 'next_n': n + 100, 'total': total,
    })


def _unique_zip_name(name, used, fallback):
    import os
    name = os.path.basename(name or '') or fallback
    base, ext = os.path.splitext(name)
    candidate, i = name, 1
    while candidate.lower() in used:
        i += 1
        candidate = f'{base} ({i}){ext}'
    used.add(candidate.lower())
    return candidate


def _zip_response(photos, zip_name):
    """Build a zip of the given ReportPhoto rows, loading one photo at a time to keep memory low."""
    import re, tempfile, zipfile
    from django.http import FileResponse
    tmp = tempfile.TemporaryFile()
    used = set()
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_STORED, allowZip64=True) as zf:
        for meta in photos:
            p = ReportPhoto.objects.filter(pk=meta.pk).only('file_data', 'file_original_name', 'file_mime').first()
            if not p or not p.file_data:
                continue
            zf.writestr(_unique_zip_name(p.file_original_name, used, f'photo-{p.pk}.jpg'), bytes(p.file_data))
    tmp.seek(0)
    safe = re.sub(r'[^A-Za-z0-9._ -]+', '_', zip_name).strip() or 'photos'
    return FileResponse(tmp, as_attachment=True, filename=f'{safe}.zip', content_type='application/zip')


@login_required
def photo_library_project_zip(request, pk):
    """Download every photo of a project as one zip."""
    project = get_object_or_404(Project, pk=pk)
    report = get_object_or_404(InstallationReport, project=project)
    photos = sorted(report.photos.defer('file_data'), key=_photo_sort_key)
    return _zip_response(photos, f'{project.project_name} photos')


@login_required
@require_POST
def photo_library_delete_folder(request, pk):
    """Superusers: remove every photo in one project's Photo Library folder. The project itself is untouched."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Superusers only'}, status=403)
    project = get_object_or_404(Project, pk=pk)
    report = InstallationReport.objects.filter(project=project).first()
    n = 0
    if report:
        for p in report.photos.defer('file_data'):
            if p.image:
                p.image.delete()
            p.delete()
            n += 1
    return JsonResponse({'ok': True, 'count': n})


@login_required
@require_POST
def photo_library_bulk(request, pk):
    """Bulk actions on selected photos of one project: download | caption | delete."""
    project = get_object_or_404(Project, pk=pk)
    report = get_object_or_404(InstallationReport, project=project)
    action = request.POST.get('action', '')
    if action == 'categorise_all':
        # every photo in this project's folder gets the chosen tags
        mode = request.POST.get('mode', 'add')
        if mode not in ('add', 'remove', 'replace', 'sync'):
            return JsonResponse({'ok': False, 'error': 'Bad mode'}, status=400)
        n = apply_categories(report.photos.defer('file_data'), mode, parse_ids(request.POST.getlist('cats')), parse_ids(request.POST.getlist('initial')))
        return JsonResponse({'ok': True, 'count': n})
    try:
        ids = [int(i) for i in request.POST.getlist('ids')]
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Bad selection'}, status=400)
    qs = report.photos.filter(pk__in=ids)
    if not ids or not qs.exists():
        return JsonResponse({'ok': False, 'error': 'No photos selected'}, status=400)

    if action == 'download':
        photos = sorted(qs.defer('file_data'), key=_photo_sort_key)
        return _zip_response(photos, f'{project.project_name} selected photos')
    if action == 'caption':
        caption = request.POST.get('caption', '').strip()[:200]
        n = qs.update(caption=caption)
        return JsonResponse({'ok': True, 'count': n, 'caption': caption})
    if action == 'categorise':
        mode = request.POST.get('mode', 'add')
        if mode not in ('add', 'remove', 'replace', 'sync'):
            return JsonResponse({'ok': False, 'error': 'Bad mode'}, status=400)
        n = apply_categories(qs.defer('file_data'), mode, parse_ids(request.POST.getlist('cats')), parse_ids(request.POST.getlist('initial')))
        return JsonResponse({'ok': True, 'count': n})
    if action == 'delete':
        n = 0
        for p in qs.defer('file_data'):
            if p.image:
                p.image.delete()
            p.delete()
            n += 1
        return JsonResponse({'ok': True, 'count': n})
    return JsonResponse({'ok': False, 'error': 'Unknown action'}, status=400)




@login_required
def satisfaction_note_file(request, pk):
    from django.http import HttpResponse, FileResponse
    note = get_object_or_404(SatisfactionNote, pk=pk)
    if note.file_data:
        resp = HttpResponse(bytes(note.file_data), content_type=note.file_mime or 'application/octet-stream')
        resp['Content-Disposition'] = f'inline; filename="{note.file_original_name or "note"}"'
        return resp
    if note.file:
        return FileResponse(note.file.open(), content_type='application/octet-stream')
    return HttpResponse('Not found', status=404)


# ── Customer Database ─────────────────────────────────────────────────────────



@login_required
def fitting_notes_list(request):
    notes = FittingNote.objects.prefetch_related('products', 'templates').all()
    products = Product.objects.filter(is_active=True).order_by('code')
    templates = PickingTemplate.objects.all()
    return render(request, 'projects/fitting_notes_list.html', {
        'notes': notes, 'products': products, 'templates': templates,
    })




@login_required
@require_POST
def fitting_note_upload(request):
    title = request.POST.get('title', '').strip()
    f = request.FILES.get('file')
    product_ids = request.POST.getlist('product_ids')
    if not f:
        return JsonResponse({'error': 'File required'}, status=400)
    err = check_upload(f, 'document')
    if err:
        return JsonResponse({'error': err}, status=400)
    if not title:
        title = f.name
    mime = f.content_type or ''
    note = FittingNote.objects.create(
        title=title,
        file_data=f.read(),
        file_mime=mime,
        file_original_name=f.name,
        notes=request.POST.get('notes', '').strip(),
        uploaded_by=request.user,
    )
    if product_ids:
        note.products.set(Product.objects.filter(pk__in=product_ids))
    template_ids = request.POST.getlist('template_ids')
    if template_ids:
        note.templates.set(PickingTemplate.objects.filter(pk__in=template_ids))
    return JsonResponse({'ok': True, 'pk': note.pk})




@login_required
@require_POST
def fitting_note_delete(request, pk):
    note = get_object_or_404(FittingNote, pk=pk)
    note.delete()
    return JsonResponse({'ok': True})




@login_required
@require_POST
def fitting_note_update(request, pk):
    note = get_object_or_404(FittingNote, pk=pk)
    data = json.loads(request.body)
    if 'title' in data:
        note.title = data['title'].strip() or note.title
    if 'notes' in data:
        note.notes = data['notes'].strip()
    if 'template_ids' in data:
        note.templates.set(PickingTemplate.objects.filter(pk__in=data['template_ids']))
    note.save()
    return JsonResponse({'ok': True})




@login_required
def fitting_note_download(request, pk):
    note = get_object_or_404(FittingNote, pk=pk)
    if note.file_data:
        from django.http import HttpResponse
        response = HttpResponse(bytes(note.file_data), content_type=note.file_mime or 'application/octet-stream')
        response['Content-Disposition'] = f'inline; filename="{note.file_original_name or note.title}"'
        return response
    from django.http import HttpResponse
    return HttpResponse('File not found', status=404)


