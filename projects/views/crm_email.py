"""Drag an email onto the CRM Contacts page: read the people on it (From / To / CC) and put them in a
"To confirm" list. Nothing joins the main contacts list until the user confirms it."""
import re
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses

from django.http import JsonResponse
from django.views.decorators.http import require_POST

from ..models import ContactRole, CrmNote, CrmOrganisation, CrmPerson, ProjectPerson
from django.contrib.auth.decorators import login_required

from .crm import _clean

OWN_DOMAINS = {'ezrshelving.com'}
FREE_MAIL = {'gmail.com', 'googlemail.com', 'outlook.com', 'hotmail.com', 'hotmail.co.uk', 'live.com', 'live.co.uk',
             'yahoo.com', 'yahoo.co.uk', 'icloud.com', 'me.com', 'aol.com', 'btinternet.com', 'sky.com', 'msn.com',
             'talktalk.net', 'virginmedia.com', 'proton.me', 'protonmail.com', 'gmx.com', 'mail.com', 'outlook.co.uk'}
SKIP_LOCAL = re.compile(r'^(no-?reply|do-?not-?reply|donotreply|mailer-daemon|postmaster|bounce|notifications?)\b', re.I)
SECOND_LEVEL = {'co', 'com', 'org', 'net', 'ac', 'gov', 'ltd', 'plc', 'sch', 'nhs'}
PHONE_RE = re.compile(r'(?:\+?\d[\d ()\-]{8,}\d)')
COMPANY_RE = re.compile(r'\b(ltd|limited|llp|plc|architects|group|associates|partnership|contractors|builders|holdings|developments|properties)\b', re.I)
MAX_BYTES = 15 * 1024 * 1024


# ── reading the email file ──────────────────────────────────────────────────────

def _norm_id(v):
    return re.sub(r'\s+', '', (v or '')).strip('<>').lower()


def _ids(v):
    return [_norm_id(x) for x in re.findall(r'<[^<>\s]+>', v or '')]


def _html_to_text(html_text):
    import html as _html
    t = re.sub(r'(?is)<(script|style).*?</\1>', '', html_text)
    t = re.sub(r'(?i)<(br|/p|/div|/tr|/li)\s*/?>', '\n', t)
    t = _html.unescape(re.sub(r'<[^>]+>', ' ', t))
    return re.sub(r'\n\s*\n\s*\n+', '\n\n', re.sub(r'[ \t\xa0]+', ' ', t)).strip()


def _headers_info(get_all, get):
    """Everything we keep from the message headers (works for .eml and for .msg transport headers)."""
    pairs = getaddresses([str(h) for k in ('from', 'to', 'cc') for h in (get_all(k) or [])])
    refs = _ids(str(get('references') or '')) + _ids(str(get('in-reply-to') or ''))
    mid = (_ids(str(get('message-id') or '')) or [''])[0]
    return {'pairs': pairs, 'message_id': mid, 'refs': [r for r in dict.fromkeys(refs) if r != mid],
            'from_text': str(get('from') or ''), 'to_text': str(get('to') or ''), 'cc_text': str(get('cc') or ''),
            'date': str(get('date') or '')}


def _parse_eml_full(data):
    msg = BytesParser(policy=policy.default).parsebytes(data)
    info = _headers_info(msg.get_all, msg.get)
    info['subject'] = str(msg.get('subject') or '')
    body = ''
    part = msg.get_body(preferencelist=('plain', 'html'))
    if part is not None:
        try:
            body = part.get_content()
        except Exception:
            body = ''
        if part.get_content_type() == 'text/html':
            body = _html_to_text(body)
    info['body'] = body
    atts = []
    for part in msg.iter_attachments():
        try:
            if part.get_content_type() == 'message/rfc822':
                inner = part.get_payload()[0] if part.get_payload() else None
                payload = inner.as_bytes() if inner is not None else b''
                name = (str(inner.get('subject') or 'attached email') if inner is not None else 'attached email')[:120] + '.eml'
            else:
                payload = part.get_payload(decode=True) or b''
                name = part.get_filename() or ''
            if not name or not payload:
                continue
            mime = part.get_content_type()
            if part.get_content_disposition() == 'inline' and mime.startswith('image/') and len(payload) < 50000:
                continue                                     # signature logos and similar
            atts.append((name[:255], mime, payload))
        except Exception:
            continue
    info['attachments'] = atts
    return info


def _parse_msg_full(data):
    import io
    import olefile                      # only needed for Outlook .msg files
    ole = olefile.OleFileIO(io.BytesIO(data))

    def raw(path):
        return ole.openstream(path).read() if ole.exists(path) else None

    def stream(path):
        for suffix, enc in (('001F', 'utf-16-le'), ('001E', 'latin-1')):
            p = path + suffix
            if ole.exists(p):
                return ole.openstream(p).read().decode(enc, 'ignore').strip('\x00')
        return ''
    subject = stream('__substg1.0_0037')
    body = stream('__substg1.0_1000')
    if not body:
        rtf_html = raw('__substg1.0_1013' + '0102')
        if rtf_html:
            body = _html_to_text(rtf_html.decode('utf-8', 'ignore'))
    headers = stream('__substg1.0_007D')
    info = {'subject': subject, 'body': body}
    if headers:
        hdr = BytesParser(policy=policy.default).parsebytes(headers.encode('utf-8', 'ignore') + b'\n\n')
        info.update(_headers_info(hdr.get_all, hdr.get))
    else:
        info.update({'pairs': [], 'message_id': '', 'refs': [], 'from_text': '', 'to_text': '', 'cc_text': '', 'date': ''})
    if not info['pairs']:
        sender_addr = stream('__substg1.0_5D01') or stream('__substg1.0_0C1F')
        sender_name = stream('__substg1.0_0C1A')
        if sender_addr:
            info['pairs'].append((sender_name, sender_addr))
            info['from_text'] = f'{sender_name} <{sender_addr}>'.strip()
        tos = []
        for entry in ole.listdir(storages=True, streams=False):
            if entry and entry[0].startswith('__recip_version1.0_') and len(entry) == 1:
                base = entry[0] + '/'
                addr = stream(base + '__substg1.0_39FE') or stream(base + '__substg1.0_3003')
                name = stream(base + '__substg1.0_3001')
                info['pairs'].append((name, addr))
                tos.append(f'{name} <{addr}>'.strip())
        info['to_text'] = ', '.join(tos)
    atts = []
    for entry in ole.listdir(storages=True, streams=False):
        if entry and entry[0].startswith('__attach_version1.0_') and len(entry) == 1:
            base = entry[0] + '/'
            name = stream(base + '__substg1.0_3707') or stream(base + '__substg1.0_3704')
            payload = raw(base + '__substg1.0_37010102')
            if name and payload:
                atts.append((name[:255], stream(base + '__substg1.0_370E') or 'application/octet-stream', payload))
    ole.close()
    info['attachments'] = atts
    return info


def read_email_full(name, data):
    if name.lower().endswith('.msg') or data[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
        return _parse_msg_full(data)
    return _parse_eml_full(data)


def read_email(name, data):
    i = read_email_full(name, data)
    return i['subject'], i['date'], i['pairs'], i['body']


# ── turning addresses into suggested people ─────────────────────────────────────

def _domain(addr):
    return addr.rsplit('@', 1)[-1].lower().strip()


def _name_from_address(addr):
    local = addr.split('@')[0]
    return ' '.join(w.capitalize() for w in re.split(r'[._\-+]+', local) if w and not w.isdigit()) or addr


def _company_from_domain(domain):
    parts = domain.split('.')[:-1]
    while len(parts) > 1 and parts[-1] in SECOND_LEVEL:
        parts.pop()
    return parts[-1].capitalize() if parts else ''


def _signature_bits(name, body):
    """Best effort: find the person's name near the end of the email and read job title, phone, company below it."""
    if not name or not body:
        return {}
    lines = [l.strip() for l in body.splitlines()]
    idx = None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].lower() == name.lower() or (len(name) > 5 and name.lower() in lines[i].lower() and len(lines[i]) < len(name) + 12):
            idx = i
            break
    if idx is None:
        return {}
    out = {}
    block = [l for l in lines[idx + 1: idx + 9] if l]
    for l in block:
        if 'phone' not in out:
            m = PHONE_RE.search(l)
            if m and '@' not in l:
                out['phone'] = m.group(0).strip()
                continue
        if 'job' not in out and not re.search(r'\d|@|www\.|http', l) and 2 < len(l) < 60 and not COMPANY_RE.search(l):
            out['job'] = l
            continue
        if 'company' not in out and COMPANY_RE.search(l) and not re.search(r'@|www\.|http', l) and len(l) < 80:
            out['company'] = l
    return out


def _find_company(domain, sig_company):
    """(organisation or None, company name text, guessed?)"""
    if domain and domain not in FREE_MAIL:
        for p in CrmPerson.objects.filter(pending=False, organisation__isnull=False, email__iendswith='@' + domain)[:1]:
            return p.organisation, p.organisation.name, False
        o = CrmOrganisation.objects.filter(email__iendswith='@' + domain).first()
        if o:
            return o, o.name, False
    if sig_company:
        o = CrmOrganisation.objects.filter(name__iexact=sig_company).first()
        return o, sig_company, False
    if domain and domain not in FREE_MAIL:
        guess = _company_from_domain(domain)
        o = CrmOrganisation.objects.filter(name__iexact=guess).first()
        return o, guess, o is None
    return None, '', False


def suggest_from_email(filename, data, project=None, info=None):
    """Create pending people for everyone on the email (and put them on the project, if given).
    Returns (subject, added, existing, skipped)."""
    info = info or read_email_full(filename, data)
    subject, date, pairs, body = info['subject'], info['date'], info['pairs'], info['body']
    note = ('Email: ' + subject)[:260] + (' (' + date[:25] + ')' if date else '')
    seen, added, existing, skipped = set(), [], [], 0

    def on_project(person):
        # existing contacts come in with their usual role; anyone already on this project is left as they are
        if project is not None and not ProjectPerson.objects.filter(project=project, person=person).exists():
            ProjectPerson.objects.create(project=project, person=person, role=person.usual_role)
    for display, addr in pairs:
        addr = (addr or '').strip().lower()
        if '@' not in addr or addr in seen:
            continue
        seen.add(addr)
        dom = _domain(addr)
        if dom in OWN_DOMAINS or SKIP_LOCAL.match(addr.split('@')[0]):
            skipped += 1
            continue
        dup = CrmPerson.objects.filter(email__iexact=addr).first()
        if dup:
            existing.append(dup.name)
            on_project(dup)
            continue
        name = (display or '').strip().strip('"\'') or _name_from_address(addr)
        if ',' in name:                                     # "Smith, John" -> "John Smith"
            a, b = [x.strip() for x in name.split(',', 1)]
            name = (b + ' ' + a).strip()
        sig = _signature_bits(name, body)
        org, company, guessed = _find_company(dom, sig.get('company', ''))
        person = CrmPerson.objects.create(name=name[:200], email=addr[:254], phone=sig.get('phone', '')[:40],
                                          job_title=sig.get('job', '')[:100], pending=True,
                                          pending_company=company[:200], pending_guess=guessed, source_note=note)
        on_project(person)
        added.append(person)
    return subject, added, existing, skipped


# ── views ───────────────────────────────────────────────────────────────────────

@login_required
@require_POST
def crm_email_upload(request):
    files = request.FILES.getlist('files')[:20]
    if not files:
        return JsonResponse({'ok': False, 'error': 'No file received. Try saving the email from Outlook first (File > Save As), then choose it here.'}, status=400)
    added = skipped = 0
    existing, errors = [], []
    for f in files:
        if f.size > MAX_BYTES:
            errors.append(f.name + ' is too big')
            continue
        try:
            _, a, e, s = suggest_from_email(f.name, f.read())
        except ImportError:
            return JsonResponse({'ok': False, 'error': 'Reading Outlook .msg files needs the olefile package on the server (pip install olefile). Saving the email as .eml works without it.'}, status=500)
        except Exception:
            errors.append("Could not read " + f.name)
            continue
        added += len(a)
        existing += e
        skipped += s
    return JsonResponse({'ok': True, 'added': added, 'existing': existing, 'skipped': skipped, 'errors': errors})


@login_required
@require_POST
def crm_pending_confirm(request, pk):
    p = CrmPerson.objects.filter(pk=pk, pending=True).first()
    if not p:
        return JsonResponse({'ok': False, 'error': 'Already confirmed or discarded'}, status=404)
    name = _clean(request, 'name', 200)
    email = _clean(request, 'email', 254)
    if not name:
        return JsonResponse({'ok': False, 'error': 'Give the person a name'}, status=400)
    if email and CrmPerson.objects.filter(email__iexact=email, pending=False).exclude(pk=p.pk).exists():
        return JsonResponse({'ok': False, 'error': 'Someone with that email is already in Contacts. Discard this one.'}, status=409)
    company = _clean(request, 'company', 200)
    org = None
    if company:
        org = CrmOrganisation.objects.filter(name__iexact=company).first() or CrmOrganisation.objects.create(name=company, org_type='other')
    rid = request.POST.get('role') or ''
    p.name, p.email, p.job_title, p.phone = name, email, _clean(request, 'job_title', 100), _clean(request, 'phone', 40)
    p.organisation = org
    p.usual_role = ContactRole.objects.filter(pk=rid).first() if rid.isdigit() else None
    p.pending, p.pending_company, p.pending_guess = False, '', False
    note, p.source_note = p.source_note, ''
    p.save()
    if p.usual_role:                     # the role chosen here is also their role on the projects they came in on
        for link in p.project_links.filter(role__isnull=True):
            if p.project_links.filter(project=link.project, role=p.usual_role).exists():
                link.delete()
            else:
                link.role = p.usual_role
                link.save(update_fields=['role'])
    if note:
        CrmNote.objects.create(person=p, kind='email', text=note, created_by=request.user)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def crm_pending_discard(request, pk):
    CrmPerson.objects.filter(pk=pk, pending=True).delete()
    return JsonResponse({'ok': True})
