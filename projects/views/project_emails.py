"""Emails stored on a project . Drag an email onto the project's Documents page:
the email file is kept as a document (titled with its subject, editable), each attachment becomes its own
document connected to it, the people on it go on the project's People list as "to confirm", and a newer
copy of the same conversation replaces the older stored one."""
import os
import re
from email.utils import parsedate_to_datetime

from django.db.models import F, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ..fields import abs_path
from ..models import Project, ProjectDocument, ProjectEmail, ProjectEmailAttachment
from django.contrib.auth.decorators import login_required

from .crm import superuser_only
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


def _title(subject, filename=''):
    t = (subject or '').strip() or os.path.splitext(filename or '')[0].strip() or '(no subject)'
    return t[:200]


def _mime_for(filename):
    return 'application/vnd.ms-outlook' if (filename or '').lower().endswith('.msg') else 'message/rfc822'


def remove_doc(doc):
    """Delete a document and, when the bytes live on disk, the file too."""
    full = abs_path(getattr(doc, 'file_data_path', '') or '')
    doc.delete()
    if full and os.path.isfile(full):
        try:
            os.remove(full)
        except OSError:
            pass


def delete_email(email_obj):
    """Remove an email with its stored file and every attachment that came with it."""
    for d in list(email_obj.attachment_docs.all()):
        remove_doc(d)
    if email_obj.document_id:
        remove_doc(email_obj.document)
    email_obj.delete()


def _doc_size(d):
    return len(bytes(d.file_data or b''))


def _new_doc(project, user, name, filename, mime, payload, doc_type, from_email=None):
    return ProjectDocument.objects.create(project=project, name=name[:200], file_original_name=(filename or name)[:200],
                                          file_mime=(mime or 'application/octet-stream')[:100], file_data=payload,
                                          doc_type=doc_type, uploaded_by=user, from_email=from_email)


def _add_attachments(email_obj, atts, user):
    """Keep every old attachment; add new ones unless same name and size. Returns a note about any not stored."""
    have, used = set(), 0
    for d in email_obj.attachment_docs.all():
        n = _doc_size(d)
        have.add((d.file_original_name, n))
        used += n
    skipped = []
    for name, mime, payload in atts:
        if (name, len(payload)) in have:
            continue
        if used + len(payload) > MAX_ATTACH_TOTAL:
            skipped.append(name)
            continue
        _new_doc(email_obj.project, user, name, name, mime, payload, 'other', from_email=email_obj)
        have.add((name, len(payload)))
        used += len(payload)
    return ('Not stored (over the 25 MB limit): ' + ', '.join(skipped))[:200] if skipped else ''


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
    """Move an older stored email's attachments into the target and delete it (and its stored file)."""
    have = {(d.file_original_name, _doc_size(d)) for d in target.attachment_docs.all()}
    for d in list(other.attachment_docs.all()):
        if (d.file_original_name, _doc_size(d)) in have:
            remove_doc(d)
        else:
            d.from_email = target
            d.save(update_fields=['from_email'])
    target.refs = ' '.join(dict.fromkeys(target.refs.split() + other.refs.split() + ([other.message_id] if other.message_id else [])))
    delete_email(other)


def _refresh_file(target, user, filename, data, old_subject):
    """A newer copy of the same conversation: keep the stored file current. A title the user changed is left alone."""
    doc = target.document
    if doc is None:
        doc = _new_doc(target.project, user, _title(target.subject, filename), filename, _mime_for(filename), data, 'email')
        target.document = doc
        return
    keep_title = doc.name.strip() != _title(old_subject).strip() and doc.name.strip() != ''
    doc.file_data = data
    doc.file_original_name = filename[:200]
    doc.file_mime = _mime_for(filename)
    if not keep_title:
        doc.name = _title(target.subject, filename)
    doc.save()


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
            old_subject = target.subject
            _apply(target, info)
            _refresh_file(target, user, filename, data, old_subject)
            target.attachments_note = _add_attachments(target, info['attachments'], user)
            target.save()
            return target, 'updated'
    e = ProjectEmail(project=project, added_by=user)
    _apply(e, info)
    e.save()
    e.document = _new_doc(project, user, _title(e.subject, filename), filename, _mime_for(filename), data, 'email')
    e.attachments_note = _add_attachments(e, info['attachments'], user)
    # no thread IDs to go on: same subject and a shared person looks like the same conversation
    key, people = _subject_key(info['subject']), _addrs(info)
    for o in existing:
        if key and _subject_key(o.subject) == key and (_email_addrs(o) & people):
            e.update_of = o
            break
    e.save()
    return e, ('maybe_update' if e.update_of_id else 'new')


def ensure_converted(project):
    """Emails stored before the Emails tab was merged into Documents: give each one a document (a plain-text copy)
    and turn its attachments into documents. Safe to run again; it only touches what is not converted yet."""
    for e in project.emails.filter(document__isnull=True):
        text = 'Subject: %s\nFrom: %s\nTo: %s\nCc: %s\nDate: %s\n\n%s\n' % (e.subject, e.sender, e.to_text, e.cc_text, e.date_text, e.body)
        safe = re.sub(r'[^\w \-.()]+', '', e.subject or 'email')[:80].strip() or 'email'
        d = _new_doc(project, e.added_by, _title(e.subject), safe + '.txt', 'text/plain; charset=utf-8', text.encode('utf-8'), 'email')
        ProjectDocument.objects.filter(pk=d.pk).update(uploaded_at=e.added_at)
        e.document = d
        e.save(update_fields=['document'])
        for a in list(e.attachments.all()):
            ad = _new_doc(project, e.added_by, a.filename, a.filename, a.mime, bytes(a.file_data or b''), 'other', from_email=e)
            ProjectDocument.objects.filter(pk=ad.pk).update(uploaded_at=e.added_at)
            full = abs_path(getattr(a, 'file_data_path', '') or '')
            a.delete()
            if full and os.path.isfile(full):
                try:
                    os.remove(full)
                except OSError:
                    pass


# ── views ───────────────────────────────────────────────────────────────────────

@login_required
def project_emails(request, pk):
    """The Emails tab is now part of the Documents page."""
    return redirect('project_files_page', pk=pk)


@login_required
@require_POST
def project_email_upload(request, pk):
    project = get_object_or_404(Project, pk=pk)
    files = request.FILES.getlist('files')[:10]
    if not files:
        return JsonResponse({'ok': False, 'error': 'No file received. Save the email from Outlook (File > Save As) and choose it here.'}, status=400)
    res = {'ok': True, 'new': 0, 'updated': 0, 'duplicate': 0, 'maybe': 0, 'people': 0, 'attachments': 0, 'errors': []}
    for f in files:
        if f.size > MAX_FILE:
            res['errors'].append(f.name + ' is too big (over 40 MB)')
            continue
        data = f.read()
        try:
            before = ProjectDocument.objects.filter(project=project, from_email__isnull=False).count()
            e, status = store_email(project, request.user, f.name, data)
            res['attachments'] += ProjectDocument.objects.filter(project=project, from_email__isnull=False).count() - before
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


@login_required
@require_POST
def project_people_email_drop(request, pk):
    """Drop an email on the People tab: only the people on it are added (as "to confirm"); the email is not stored."""
    project = get_object_or_404(Project, pk=pk)
    files = request.FILES.getlist('files')[:10]
    if not files:
        return JsonResponse({'ok': False, 'error': 'No file received. Save the email from Outlook (File > Save As) and choose it here.'}, status=400)
    res = {'ok': True, 'people': 0, 'existing': 0, 'errors': []}
    for f in files:
        if f.size > MAX_FILE:
            res['errors'].append(f.name + ' is too big (over 40 MB)')
            continue
        try:
            _, added, existing, _ = suggest_from_email(f.name, f.read(), project=project)
        except ImportError:
            return JsonResponse({'ok': False, 'error': 'Reading Outlook .msg files needs the olefile package on the server (pip install olefile). Saving the email as .eml works without it.'}, status=500)
        except Exception:
            res['errors'].append('Could not read ' + f.name)
            continue
        res['people'] += len(added)
        res['existing'] += len(existing)
    return JsonResponse(res)


@login_required
def project_email_attachment(request, pk, att_pk):
    """Old route for attachments stored before the merge; they are documents now."""
    from django.http import HttpResponse
    a = get_object_or_404(ProjectEmailAttachment, pk=att_pk, email__project_id=pk)
    resp = HttpResponse(bytes(a.file_data or b''), content_type='application/octet-stream')
    resp['Content-Disposition'] = 'attachment; filename="%s"' % a.filename.replace('"', '').replace('\r', '').replace('\n', '')
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@login_required
def project_email_detail(request, pk, email_pk):
    e = get_object_or_404(ProjectEmail.objects.select_related('update_of'), pk=email_pk, project_id=pk)
    return JsonResponse({'ok': True, 'subject': e.subject, 'sender': e.sender, 'to': e.to_text, 'cc': e.cc_text,
                         'date': e.date_text, 'body': e.body, 'note': e.attachments_note,
                         'update_of': e.update_of.subject if e.update_of_id else ''})


@superuser_only
@require_POST
def project_email_delete(request, pk, email_pk):
    e = get_object_or_404(ProjectEmail, pk=email_pk, project_id=pk)
    delete_email(e)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def project_email_resolve(request, pk, email_pk):
    """For an email that looks like a newer copy of another: 'replace' the old one, or 'keep' both."""
    e = get_object_or_404(ProjectEmail, pk=email_pk, project_id=pk)
    old = e.update_of
    if request.POST.get('action') == 'replace' and old:
        e.update_of = None
        e.save(update_fields=['update_of'])
        _merge_into(e, old)
        e.save()
    e.update_of = None
    e.save()
    return JsonResponse({'ok': True})
