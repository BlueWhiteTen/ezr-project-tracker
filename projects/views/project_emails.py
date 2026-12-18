"""Emails stored on a project (superusers only for now). Drag an email onto the project's Emails tab:
the text and attachments are kept, the people on it go on the project's People list as "to confirm",
and a newer copy of the same conversation replaces the older stored one."""
import os
import re
from email.utils import parsedate_to_datetime

from django.db.models import F, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from ..fields import abs_path
from ..models import CrmOrganisation, CrmPerson, Project, ProjectEmail, ProjectEmailAttachment
from .crm import _ctx_base, superuser_only
from .crm_email import read_email_full, suggest_from_email

MAX_FILE = 40 * 1024 * 1024          # one dropped email file
MAX_ATTACH_TOTAL = 25 * 1024 * 1024  # attachments kept per email


def _subject_key(subject):
    s = (subject or '').lower().strip()
    while True:
        n = re.sub(r'^(re|fw|fwd|aw|sv)\s*:\s*', '', s)
        if n == s:
            return s
        s = n


def _addrs(info):
    return {(a or '').lower() for _, a in info['pairs'] if a}


def _email_addrs(e):
    return {a.lower() for a in re.findall(r'[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+', f'{e.sender} {e.to_text} {e.cc_text}')}


def _sent_at(date_text):
    try:
        return parsedate_to_datetime(date_text) if date_text else None
    except Exception:
        return None


def _add_attachments(email_obj, atts):
    """Keep every old attachment; add new ones unless same name and size. Returns a note about any not stored."""
    have = {(a.filename, a.size) for a in email_obj.attachments.all()}
    used = sum(a.size for a in email_obj.attachments.all())
    skipped = []
    for name, mime, payload in atts:
        if (name, len(payload)) in have:
            continue
        if used + len(payload) > MAX_ATTACH_TOTAL:
            skipped.append(name)
            continue
        ProjectEmailAttachment.objects.create(email=email_obj, filename=name, mime=mime[:100], size=len(payload), file_data=payload)
        have.add((name, len(payload)))
        used += len(payload)
    return ('Not stored (over the 25 MB limit): ' + ', '.join(skipped))[:200] if skipped else ''


def _delete_files(email_obj):
    for a in email_obj.attachments.all():
        full = abs_path(getattr(a, 'file_data_path', '') or '')
        if full and os.path.isfile(full):
            try:
                os.remove(full)
            except OSError:
                pass


def _apply(target, info):
    target.subject = info['subject'][:300]
    target.sender = info['from_text'][:300]
    target.to_text, target.cc_text = info['to_text'], info['cc_text']
    target.date_text = info['date'][:60]
    target.sent_at = _sent_at(info['date'])
    target.body = info['body']
    if info['message_id']:
        target.message_id = info['message_id']
    target.refs = ' '.join(dict.fromkeys(target.refs.split() + info['refs']))


def _merge_into(target, other):
    """Move an older stored email's attachments into the target and delete it."""
    for a in other.attachments.all():
        if not target.attachments.filter(filename=a.filename, size=a.size).exists():
            a.email = target
            a.save()
    target.refs = ' '.join(dict.fromkeys(target.refs.split() + other.refs.split() + ([other.message_id] if other.message_id else [])))
    other.delete()


def store_email(project, user, filename, data):
    """Returns (email, status) where status is new / updated / duplicate / maybe_update."""
    info = read_email_full(filename, data)
    mid, refs = info['message_id'], set(info['refs'])
    existing = list(project.emails.all())
    if mid:
        for e in existing:
            if e.message_id == mid or mid in e.refs.split():
                return e, 'duplicate'               # we already hold this one, or a newer version of its thread
        older = [e for e in existing if e.message_id and e.message_id in refs]
        if older:
            older.sort(key=lambda e: e.added_at)
            target = older[-1]
            for o in older[:-1]:
                _merge_into(target, o)
            _apply(target, info)
            note = _add_attachments(target, info['attachments'])
            target.attachments_note = note
            target.save()
            return target, 'updated'
    e = ProjectEmail(project=project, added_by=user)
    _apply(e, info)
    e.save()
    e.attachments_note = _add_attachments(e, info['attachments'])
    # no thread IDs to go on: same subject and a shared person looks like the same conversation
    key, people = _subject_key(info['subject']), _addrs(info)
    for o in existing:
        if key and _subject_key(o.subject) == key and (_email_addrs(o) & people):
            e.update_of = o
            break
    e.save()
    return e, ('maybe_update' if e.update_of_id else 'new')


# ── views ───────────────────────────────────────────────────────────────────────

@superuser_only
def project_emails(request, pk):
    project = get_object_or_404(Project, pk=pk)
    q = (request.GET.get('q') or '').strip()
    qs = project.emails.prefetch_related('attachments').select_related('update_of')
    if q:
        qs = qs.filter(Q(subject__icontains=q) | Q(body__icontains=q) | Q(sender__icontains=q) | Q(to_text__icontains=q)
                       | Q(attachments__filename__icontains=q)).distinct()
    qs = qs.order_by(F('sent_at').desc(nulls_last=True), '-added_at')
    pending = (CrmPerson.objects.filter(pending=True, project_links__project=project).distinct().order_by('name'))
    ctx = _ctx_base()
    ctx.update({'project': project, 'emails': qs, 'q': q, 'pending': list(pending), 'n_emails': project.emails.count(),
                'all_orgs': list(CrmOrganisation.objects.values_list('name', flat=True).order_by('name'))})
    return render(request, 'projects/project_emails.html', ctx)


@superuser_only
@require_POST
def project_email_upload(request, pk):
    project = get_object_or_404(Project, pk=pk)
    files = request.FILES.getlist('files')[:10]
    if not files:
        return JsonResponse({'ok': False, 'error': 'No file received. Save the email from Outlook (File > Save As) and choose it here.'}, status=400)
    res = {'ok': True, 'new': 0, 'updated': 0, 'duplicate': 0, 'maybe': 0, 'people': 0, 'errors': []}
    for f in files:
        if f.size > MAX_FILE:
            res['errors'].append(f.name + ' is too big (over 40 MB)')
            continue
        data = f.read()
        try:
            e, status = store_email(project, request.user, f.name, data)
        except ImportError:
            return JsonResponse({'ok': False, 'error': 'Reading Outlook .msg files needs the olefile package on the server (pip install olefile). Saving the email as .eml works without it.'}, status=500)
        except Exception:
            res['errors'].append('Could not read ' + f.name)
            continue
        res[{'maybe_update': 'maybe'}.get(status, status)] += 1
        if status != 'duplicate':
            _, added, _, _ = suggest_from_email(f.name, data, project=project)
            res['people'] += len(added)
    return JsonResponse(res)


@superuser_only
def project_email_attachment(request, pk, att_pk):
    a = get_object_or_404(ProjectEmailAttachment, pk=att_pk, email__project_id=pk)
    resp = HttpResponse(bytes(a.file_data or b''), content_type='application/octet-stream')
    resp['Content-Disposition'] = 'attachment; filename="%s"' % a.filename.replace('"', '').replace('\r', '').replace('\n', '')
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@superuser_only
@require_POST
def project_email_delete(request, pk, email_pk):
    e = get_object_or_404(ProjectEmail, pk=email_pk, project_id=pk)
    _delete_files(e)
    e.delete()
    return JsonResponse({'ok': True})


@superuser_only
@require_POST
def project_email_resolve(request, pk, email_pk):
    """For an email that looks like a newer copy of another: 'replace' the old one, or 'keep' both."""
    e = get_object_or_404(ProjectEmail, pk=email_pk, project_id=pk)
    old = e.update_of
    if request.POST.get('action') == 'replace' and old:
        for a in old.attachments.all():
            if not e.attachments.filter(filename=a.filename, size=a.size).exists():
                a.email = e
                a.save()
        e.refs = ' '.join(dict.fromkeys(e.refs.split() + old.refs.split() + ([old.message_id] if old.message_id else [])))
        old.delete()
    e.update_of = None
    e.save()
    return JsonResponse({'ok': True})
