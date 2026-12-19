"""Tidy up: suggests customers and contacts that look like duplicates. It only suggests: nothing is merged
until a superuser clicks, and a pair marked "not a duplicate" never comes back."""
import re
from collections import defaultdict
from itertools import combinations

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from ..models import CrmNote, CrmPerson, CustomerProfile, DuplicateDismissal, ProjectPerson
from .crm import superuser_only

COUNT_KEY = 'tidy_count_v1'
NOISE = {'ltd', 'limited', 'plc', 'llp', 'inc', 'uk', 'co', 'company', 'the', 'and', 'group', 'holdings', 'england', 'gb', 'europe', 'international'}
MAX_BUCKET = 25


def _key(name):
    words = re.sub(r'[^a-z0-9 ]+', ' ', (name or '').lower().replace('&', ' and ')).split()
    return ' '.join(w for w in words if w not in NOISE)


def _pair(a, b):
    return (a, b) if a < b else (b, a)


def _dismissed(kind):
    return set(DuplicateDismissal.objects.filter(kind=kind).values_list('low_id', 'high_id'))


def customer_pairs():
    custs = list(CustomerProfile.objects.filter(is_active=True).select_related('parent')
                 .annotate(n_projects=Count('projects', distinct=True), n_contacts=Count('contacts', distinct=True)))
    by_id = {c.pk: c for c in custs}
    reasons = defaultdict(list)

    def add(a, b, why):
        if a.pk == b.pk:
            return
        if (a.parent_id and a.parent_id == b.pk) or (b.parent_id and b.parent_id == a.pk) or (a.parent_id and a.parent_id == b.parent_id):
            return                                   # already grouped as main + branch
        key = _pair(a.pk, b.pk)
        if why not in reasons[key]:
            reasons[key].append(why)

    keyed, first, acct, vat, mail = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    names = {}
    for c in custs:
        k = _key(c.name)
        if k:
            keyed[k].append(c)
            first[k.split()[0]].append(c)
        if c.account_number.strip():
            acct[c.account_number.strip().lower()].append(c)
        v = re.sub(r'[^a-z0-9]', '', c.vat_number.lower())
        if len(v) >= 5:
            vat[v].append(c)
        for e in {c.email, c.email2, c.email3}:
            if e and e.strip():
                mail[e.strip().lower()].append(c)
        names[c.name.strip().lower()] = c
    for group, why in ((keyed, 'Names are nearly the same'), (acct, 'Same Sage account'), (vat, 'Same VAT number'), (mail, 'Same email address')):
        for members in group.values():
            if 1 < len(members) <= MAX_BUCKET:
                for a, b in combinations(members, 2):
                    add(a, b, why)
    for members in first.values():                  # "skims" vs "skims usa": one name starts with the other
        if 1 < len(members) <= MAX_BUCKET:
            for a, b in combinations(members, 2):
                ka, kb = _key(a.name), _key(b.name)
                short, long_ = (ka, kb) if len(ka) <= len(kb) else (kb, ka)
                if len(short) >= 4 and long_.startswith(short + ' '):
                    add(a, b, 'One name starts with the other')
    for c in custs:                                  # an "also known as" that is another customer's name
        for al in c.alias_list():
            other = names.get(al.lower())
            if other:
                add(c, other, 'An "also known as" name matches')
    gone = _dismissed('customer')
    out = []
    for (x, y), why in reasons.items():
        if (x, y) in gone:
            continue
        a, b = by_id[x], by_id[y]
        out.append({'a': a, 'b': b, 'why': why,
                    'can_a_under_b': not b.parent_id and not a.branches.exists(),
                    'can_b_under_a': not a.parent_id and not b.branches.exists()})
    out.sort(key=lambda p: (-len(p['why']), p['a'].name.lower()))
    return out


def people_pairs():
    people = list(CrmPerson.objects.filter(pending=False).select_related('organisation', 'usual_role')
                  .annotate(n_projects=Count('project_links__project', distinct=True)))
    reasons = defaultdict(list)
    mail, named = defaultdict(list), defaultdict(list)
    for p in people:
        if p.email.strip():
            mail[p.email.strip().lower()].append(p)
        n = re.sub(r'\s+', ' ', p.name.strip().lower())
        if n:
            named[n].append(p)
    for members in mail.values():
        if 1 < len(members) <= MAX_BUCKET:
            for a, b in combinations(members, 2):
                reasons[_pair(a.pk, b.pk)].append('Same email address')
    for members in named.values():
        if 1 < len(members) <= MAX_BUCKET:
            for a, b in combinations(members, 2):
                if a.organisation_id == b.organisation_id or not a.organisation_id or not b.organisation_id:
                    key = _pair(a.pk, b.pk)
                    if 'Same name' not in reasons[key]:
                        reasons[key].append('Same name' + (' at the same company' if a.organisation_id and a.organisation_id == b.organisation_id else ''))
    by_id = {p.pk: p for p in people}
    gone = _dismissed('person')
    out = [{'a': by_id[x], 'b': by_id[y], 'why': why} for (x, y), why in reasons.items() if (x, y) not in gone]
    out.sort(key=lambda p: (-len(p['why']), p['a'].name.lower()))
    return out


@superuser_only
def tidy_page(request):
    cp, pp = customer_pairs(), people_pairs()
    cache.set(COUNT_KEY, len(cp) + len(pp), 600)
    return render(request, 'projects/tidy.html', {'customer_pairs': cp, 'people_pairs': pp})


@superuser_only
def tidy_count(request):
    n = cache.get(COUNT_KEY)
    if n is None:
        n = len(customer_pairs()) + len(people_pairs())
        cache.set(COUNT_KEY, n, 600)
    return JsonResponse({'n': n})


@superuser_only
@require_POST
def tidy_dismiss(request):
    kind = request.POST.get('kind')
    a, b = request.POST.get('a', ''), request.POST.get('b', '')
    if kind not in ('customer', 'person') or not (a.isdigit() and b.isdigit()) or a == b:
        return JsonResponse({'ok': False, 'error': 'Bad request'}, status=400)
    lo, hi = _pair(int(a), int(b))
    DuplicateDismissal.objects.get_or_create(kind=kind, low_id=lo, high_id=hi, defaults={'dismissed_by': request.user})
    cache.delete(COUNT_KEY)
    return JsonResponse({'ok': True})


@superuser_only
@require_POST
def crm_person_merge(request, pk):
    """Merge a duplicate contact into another. Without confirm=1 it only reports what would move."""
    src = CrmPerson.objects.filter(pk=pk).first()
    tid = request.POST.get('target') or ''
    tgt = CrmPerson.objects.filter(pk=tid).first() if tid.isdigit() else None
    if not src or not tgt or src.pk == tgt.pk:
        return JsonResponse({'ok': False, 'error': 'Pick a different person to merge into'}, status=400)
    summary = {}
    n = src.project_links.count()
    if n:
        summary['project links'] = n
    n = src.history.count()
    if n:
        summary['notes'] = n
    if request.POST.get('confirm') != '1':
        return JsonResponse({'ok': True, 'summary': summary, 'source': src.name, 'target': tgt.name})
    with transaction.atomic():
        for link in list(src.project_links.all()):
            if tgt.project_links.filter(project=link.project, role=link.role).exists():
                link.delete()
            else:
                link.person = tgt
                link.save(update_fields=['person'])
        CrmNote.objects.filter(person=src).update(person=tgt)
        for f in ('phone', 'email', 'job_title', 'notes'):
            if not getattr(tgt, f) and getattr(src, f):
                setattr(tgt, f, getattr(src, f))
        if not tgt.organisation_id and src.organisation_id:
            tgt.organisation_id = src.organisation_id
        if not tgt.usual_role_id and src.usual_role_id:
            tgt.usual_role_id = src.usual_role_id
        cc = src.customer_contact
        if cc and not tgt.customer_contact_id:
            src.customer_contact = None
            src.save(update_fields=['customer_contact'])
            tgt.customer_contact = cc
        tgt.save()
        src.delete()
    cache.delete(COUNT_KEY)
    return JsonResponse({'ok': True})
