"""CRM: stakeholders (architects, contractors, ...) linked to projects through a role.
Everyone who is logged in can view, add and edit; deleting, merging and the Roles list are superusers only."""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ..models import (ContactRole, CrmNote, CrmOrganisation, CrmPerson, CustomerContact, CustomerProfile,
                      Project, ProjectPerson, Reminder)


def superuser_only(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_superuser:
            return HttpResponseForbidden('Only superusers can use this part of the tracker for now.')
        return view(request, *args, **kwargs)
    return wrapper


def _clean(request, name, n):
    return (request.POST.get(name) or '').strip()[:n]


def _person_ctx(link):
    p = link.person
    return {'link': link, 'person': p, 'org': p.organisation}


def _ctx_base():
    return {'roles': list(ContactRole.objects.all()), 'org_types': CrmOrganisation.TYPES}


# ── Project: the "People" tab ───────────────────────────────────────────────────

@login_required
def project_people(request, pk):
    project = get_object_or_404(Project, pk=pk)
    links = (project.people_links.select_related('person__organisation', 'role')
             .annotate(other=Count('person__project_links', distinct=True)))
    rows = []
    for l in links:
        l.other_projects = max(0, l.other - 1)
        rows.append(l)
    ctx = _ctx_base()
    pending = CrmPerson.objects.filter(pending=True, project_links__project=project).distinct().order_by('name')
    ctx.update({'project': project, 'links': rows, 'pending': list(pending),
                'all_orgs': list(CrmOrganisation.objects.values_list('name', flat=True).order_by('name'))})
    return render(request, 'projects/project_people.html', ctx)


@login_required
def crm_search(request):
    q = (request.GET.get('q') or '').strip()
    people, contacts, orgs = [], [], []
    if q:
        for p in (CrmPerson.objects.filter(pending=False).filter(Q(name__icontains=q) | Q(organisation__name__icontains=q))
                  .select_related('organisation').annotate(n=Count('project_links', distinct=True))[:8]):
            people.append({'id': p.pk, 'name': p.name, 'org': p.organisation.name if p.organisation else '',
                           'job': p.job_title, 'n': p.n, 'role': p.usual_role_id or ''})
        linked = CrmPerson.objects.exclude(customer_contact=None).values_list('customer_contact_id', flat=True)
        for c in (CustomerContact.objects.filter(Q(name__icontains=q) | Q(customer__name__icontains=q))
                  .exclude(pk__in=linked).select_related('customer')[:6]):
            contacts.append({'id': c.pk, 'name': c.name, 'org': c.customer.name, 'job': c.role})
    for o in CrmOrganisation.objects.filter(name__icontains=q)[:6] if q else []:
        orgs.append({'id': o.pk, 'name': o.name, 'type': o.get_org_type_display()})
    return JsonResponse({'people': people, 'contacts': contacts, 'orgs': orgs})


def _org_for_customer(cp):
    org = CrmOrganisation.objects.filter(customer_profile=cp).first()
    if not org:
        org = CrmOrganisation.objects.create(name=cp.name, org_type='customer', customer_profile=cp,
                                             phone=cp.phone, email=cp.email, town=cp.town)
    return org


@login_required
@require_POST
def project_people_add(request, pk):
    project = get_object_or_404(Project, pk=pk)
    rid = request.POST.get('role') or ''
    role = ContactRole.objects.filter(pk=rid).first() if rid.isdigit() else None
    person = None
    if (request.POST.get('person') or '').isdigit():
        person = CrmPerson.objects.filter(pk=request.POST['person']).first()
    elif (request.POST.get('contact') or '').isdigit():
        cc = CustomerContact.objects.filter(pk=request.POST['contact']).select_related('customer').first()
        if cc:
            person = CrmPerson.objects.filter(customer_contact=cc).first()
            if not person:
                person = CrmPerson.objects.create(organisation=_org_for_customer(cc.customer), name=cc.name,
                                                  job_title=cc.role, phone=cc.phone, email=cc.email, customer_contact=cc)
    else:
        name = _clean(request, 'name', 200)
        if not name:
            return JsonResponse({'ok': False, 'error': 'Give the person a name'}, status=400)
        org = None
        if (request.POST.get('org') or '').isdigit():
            org = CrmOrganisation.objects.filter(pk=request.POST['org']).first()
        elif _clean(request, 'org_name', 200):
            on = _clean(request, 'org_name', 200)
            org = CrmOrganisation.objects.filter(name__iexact=on).first() or CrmOrganisation.objects.create(
                name=on, org_type=request.POST.get('org_type') if request.POST.get('org_type') in dict(CrmOrganisation.TYPES) else 'other')
        person = CrmPerson.objects.create(organisation=org, name=name, job_title=_clean(request, 'job_title', 100),
                                          phone=_clean(request, 'phone', 40), email=_clean(request, 'email', 254))
    if not person:
        return JsonResponse({'ok': False, 'error': 'Could not find that person'}, status=400)
    if 'role' not in request.POST and person.usual_role_id:      # no role sent at all: use their usual role
        role = person.usual_role
    link, created = ProjectPerson.objects.get_or_create(project=project, person=person, role=role,
                                                        defaults={'note': _clean(request, 'note', 300), 'added_by': request.user})
    if not created:
        return JsonResponse({'ok': False, 'error': 'They are already on this project with that role'}, status=400)
    if role and not person.usual_role_id:          # first role given becomes their usual role (future projects only)
        person.usual_role = role
        person.save(update_fields=['usual_role'])
    return JsonResponse({'ok': True})


@superuser_only
@require_POST
def project_people_remove(request, pk, link_pk):
    get_object_or_404(ProjectPerson, pk=link_pk, project_id=pk).delete()
    return JsonResponse({'ok': True})


# ── Contacts overview, person and company pages ─────────────────────────────────

def _filtered_people(request):
    """People matching the Contacts page filters (search, role, sort); used by the page and the exports."""
    q = (request.GET.get('q') or '').strip()
    role = request.GET.get('role', '')
    sort = request.GET.get('sort', 'projects')
    qs = CrmPerson.objects.filter(pending=False).select_related('organisation', 'usual_role').annotate(
        n_projects=Count('project_links__project', distinct=True),
        n_customers=Count('project_links__project__customer', distinct=True))
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(organisation__name__icontains=q) | Q(job_title__icontains=q))
    if role.isdigit():
        qs = qs.filter(Q(usual_role_id=role) | Q(project_links__role_id=role))
    people = list(qs.distinct().order_by('name' if sort == 'name' else '-n_projects', 'name'))
    names = {}
    for l in ProjectPerson.objects.filter(person__in=people).select_related('role'):
        if l.role:
            names.setdefault(l.person_id, set()).add(l.role.name)
    for p in people:
        p.role_names = sorted(names.get(p.pk, []))
    if request.GET.get('group') == 'company':      # companies A-Z, people A-Z inside each, people with no company last
        people.sort(key=lambda p: (p.organisation is None, (p.organisation.name.lower() if p.organisation else ''), p.name.lower()))
    return people


def _company_groups(people):
    """The (already ordered) people split into one block per company, for the grouped Contacts view."""
    groups, last = [], object()
    for p in people:
        key = p.organisation_id
        if not groups or key != last:
            groups.append({'org': p.organisation, 'people': [], 'n': len(groups) + 1})
            last = key
        groups[-1]['people'].append(p)
    return groups


@login_required
def crm_contacts(request):
    q = (request.GET.get('q') or '').strip()
    view = request.GET.get('view', 'people')
    role = request.GET.get('role', '')
    sort = request.GET.get('sort', 'projects')
    ctx = _ctx_base()
    ctx.update({'q': q, 'view': view, 'role_sel': role, 'sort': sort})
    if view == 'companies':
        qs = CrmOrganisation.objects.annotate(n_people=Count('people', distinct=True),
                                              n_projects=Count('people__project_links__project', distinct=True))
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(town__icontains=q))
        if request.GET.get('type') in dict(CrmOrganisation.TYPES):
            qs = qs.filter(org_type=request.GET['type'])
        ctx['type_sel'] = request.GET.get('type', '')
        ctx['companies'] = qs.order_by('name' if sort == 'name' else '-n_projects', 'name')
    else:
        people = _filtered_people(request)
        ctx['people'] = people
        ctx['group'] = 'company' if request.GET.get('group') == 'company' else ''
        if ctx['group']:
            ctx['groups'] = _company_groups(people)
    ctx['all_orgs'] = list(CrmOrganisation.objects.values_list('name', flat=True).order_by('name'))
    ctx['n_people'] = CrmPerson.objects.filter(pending=False).count()
    ctx['pending'] = list(CrmPerson.objects.filter(pending=True).order_by('-created_at', 'name')) if view != 'companies' else []
    ctx['n_orgs'] = CrmOrganisation.objects.count()
    return render(request, 'projects/crm_contacts.html', ctx)


def _project_rows(links):
    return [{'project': l.project, 'role': l.role, 'note': l.note, 'who': getattr(l, 'who', None)} for l in links]


@login_required
def crm_person(request, pk):
    person = get_object_or_404(CrmPerson.objects.select_related('organisation'), pk=pk)
    if request.method == 'POST':
        if request.POST.get('action') == 'delete':
            if not request.user.is_superuser:
                return HttpResponseForbidden('Only superusers can delete contacts.')
            person.delete()
            return redirect('crm_contacts')
        if request.POST.get('action') == 'usual_role':      # future projects only; past project roles are not touched
            rid = request.POST.get('role') or ''
            person.usual_role = ContactRole.objects.filter(pk=rid).first() if rid.isdigit() else None
            person.save(update_fields=['usual_role'])
            return JsonResponse({'ok': True})
        person.name = _clean(request, 'name', 200) or person.name
        person.job_title = _clean(request, 'job_title', 100)
        person.phone = _clean(request, 'phone', 40)
        person.email = _clean(request, 'email', 254)
        person.notes = (request.POST.get('notes') or '').strip()
        org = request.POST.get('organisation', '')
        person.organisation = CrmOrganisation.objects.filter(pk=org).first() if org.isdigit() else None
        person.save()
        return redirect('crm_person', pk=pk)
    links = list(person.project_links.select_related('project', 'role').order_by('-project__created_at'))
    ctx = _ctx_base()
    ctx.update({'person': person, 'links': links, 'orgs': CrmOrganisation.objects.all(),
                'notes': person.history.select_related('created_by', 'reminder'), 'note_target': 'person', 'note_pk': person.pk,
                'n_projects': len({l.project_id for l in links}),
                'n_customers': len({l.project.customer for l in links if l.project.customer})})
    return render(request, 'projects/crm_person.html', ctx)


@login_required
def crm_company(request, pk):
    org = get_object_or_404(CrmOrganisation, pk=pk)
    if request.method == 'POST':
        if request.POST.get('action') == 'delete':
            if not request.user.is_superuser:
                return HttpResponseForbidden('Only superusers can delete companies.')
            org.delete()
            return redirect('crm_contacts')
        org.name = _clean(request, 'name', 200) or org.name
        t = request.POST.get('org_type')
        if t in dict(CrmOrganisation.TYPES):
            org.org_type = t
        org.phone = _clean(request, 'phone', 40)
        org.email = _clean(request, 'email', 254)
        org.town = _clean(request, 'town', 100)
        org.notes = (request.POST.get('notes') or '').strip()
        org.save()
        return redirect('crm_company', pk=pk)
    people = list(org.people.annotate(n=Count('project_links__project', distinct=True)))
    links = list(ProjectPerson.objects.filter(person__organisation=org).select_related('project', 'role', 'person')
                 .order_by('-project__created_at'))
    seen, projects = set(), []
    for l in links:
        if l.project_id not in seen:
            seen.add(l.project_id)
            projects.append(l)
    customers = {}
    for l in projects:
        if l.project.customer:
            customers[l.project.customer] = customers.get(l.project.customer, 0) + 1
    top = sorted(customers.items(), key=lambda kv: -kv[1])
    ctx = _ctx_base()
    ctx.update({'org': org, 'people': people, 'projects': projects, 'top_customers': top,
                'notes': org.history.select_related('created_by', 'reminder'), 'note_target': 'company', 'note_pk': org.pk,
                'top_max': top[0][1] if top else 1})
    return render(request, 'projects/crm_company.html', ctx)


# ── Roles list (superusers) ─────────────────────────────────────────────────────

@superuser_only
def crm_roles(request):
    return render(request, 'projects/crm_roles.html', {'roles': ContactRole.objects.annotate(n=Count('links')).order_by('sort_order', 'name', 'pk')})


@superuser_only
@require_POST
def crm_roles_save(request):
    action = request.POST.get('action', '')
    name = _clean(request, 'name', 80)
    if action == 'reorder':
        ids = [int(x) for x in (request.POST.get('order') or '').split(',') if x.strip().isdigit()]
        have = {r.pk: r for r in ContactRole.objects.all()}
        ordered = [have[i] for i in ids if i in have]
        ordered += [r for r in ContactRole.objects.order_by('sort_order', 'name', 'pk') if r.pk not in set(ids)]
        for n, r in enumerate(ordered, 1):
            if r.sort_order != n:
                r.sort_order = n
                r.save(update_fields=['sort_order'])
        return JsonResponse({'ok': True})
    if action == 'add':
        if not name:
            return JsonResponse({'ok': False, 'error': 'Give the role a name'}, status=400)
        if ContactRole.objects.filter(name__iexact=name).exists():
            return JsonResponse({'ok': False, 'error': 'That role already exists'}, status=400)
        nxt = (ContactRole.objects.order_by('-sort_order').values_list('sort_order', flat=True).first() or 0) + 1
        ContactRole.objects.create(name=name, sort_order=nxt)
        return JsonResponse({'ok': True})
    role = get_object_or_404(ContactRole, pk=request.POST.get('id'))
    if action == 'delete':
        role.delete()                     # people stay on their projects, just without a role
        return JsonResponse({'ok': True})
    if action == 'rename':
        if not name:
            return JsonResponse({'ok': False, 'error': 'Give the role a name'}, status=400)
        if ContactRole.objects.filter(name__iexact=name).exclude(pk=role.pk).exists():
            return JsonResponse({'ok': False, 'error': 'That role already exists'}, status=400)
        role.name = name
        role.save(update_fields=['name'])
        return JsonResponse({'ok': True})
    if action == 'move':
        lst = list(ContactRole.objects.order_by('sort_order', 'name', 'pk'))
        i = next((n for n, r in enumerate(lst) if r.pk == role.pk), None)
        j = i - 1 if request.POST.get('direction') == 'up' else i + 1
        if i is not None and 0 <= j < len(lst):
            lst[i], lst[j] = lst[j], lst[i]
        for n, r in enumerate(lst, 1):
            if r.sort_order != n:
                r.sort_order = n
                r.save(update_fields=['sort_order'])
        return JsonResponse({'ok': True})
    return JsonResponse({'ok': False, 'error': 'Unknown action'}, status=400)


# ── Used by the customer page ───────────────────────────────────────────────────

def people_on_customer_projects(customer, projects):
    """Distinct people (with roles and project count) on this customer's projects."""
    links = ProjectPerson.objects.filter(project__in=projects).select_related('person__organisation', 'role', 'project')
    out = {}
    for l in links:
        d = out.setdefault(l.person_id, {'person': l.person, 'roles': set(), 'projects': set()})
        if l.role:
            d['roles'].add(l.role.name)
        d['projects'].add(l.project_id)
    rows = [{'person': d['person'], 'roles': sorted(d['roles']), 'n': len(d['projects'])} for d in out.values()]
    return sorted(rows, key=lambda r: (-r['n'], r['person'].name))


# ── Notes / call log with optional follow-up reminder ───────────────────────────

@login_required
@require_POST
def crm_note_add(request, kind, pk):
    import datetime
    from django.utils import timezone
    target = get_object_or_404(CrmPerson if kind == 'person' else CrmOrganisation, pk=pk)
    text = (request.POST.get('text') or '').strip()
    if not text:
        return JsonResponse({'ok': False, 'error': 'Write something first'}, status=400)
    nkind = request.POST.get('kind') if request.POST.get('kind') in dict(CrmNote.KINDS) else 'note'
    follow = None
    raw = (request.POST.get('follow_up') or '').strip()
    if raw:
        try:
            follow = datetime.date.fromisoformat(raw)
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'That follow-up date is not valid'}, status=400)
    note = CrmNote(kind=nkind, text=text, follow_up=follow, created_by=request.user)
    if kind == 'person':
        note.person = target
    else:
        note.organisation = target
    if follow:
        when = timezone.make_aware(datetime.datetime.combine(follow, datetime.time(8, 0)))
        url = f'/crm/{"person" if kind == "person" else "company"}/{target.pk}/'
        note.reminder = Reminder.objects.create(notify_user=request.user, created_by=request.user, remind_at=when, url=url,
                                                message=f'Follow up with {target.name}: {text[:150]}')
    note.save()
    return JsonResponse({'ok': True})


@superuser_only
@require_POST
def crm_note_delete(request, pk):
    note = get_object_or_404(CrmNote, pk=pk)
    if note.reminder and not note.reminder.sent:
        note.reminder.delete()
    note.delete()
    return JsonResponse({'ok': True})


# ── Add person / add company from the Contacts page ─────────────────────────────

def _person_url(p):
    from django.urls import reverse
    return reverse('crm_person', args=[p.pk])


@login_required
@require_POST
def crm_person_create(request):
    name = _clean(request, 'name', 200)
    if not name:
        return JsonResponse({'ok': False, 'error': 'Give the person a name'}, status=400)
    email = _clean(request, 'email', 254)
    if request.POST.get('force') != '1':
        dup = CrmPerson.objects.filter(name__iexact=name).first()
        if not dup and email:
            dup = CrmPerson.objects.filter(email__iexact=email).first()
        if dup:
            return JsonResponse({'ok': False, 'duplicate': {'name': dup.name, 'url': _person_url(dup),
                                 'org': dup.organisation.name if dup.organisation else ''}}, status=409)
    org = None
    if (request.POST.get('org') or '').isdigit():
        org = CrmOrganisation.objects.filter(pk=request.POST['org']).first()
    elif _clean(request, 'org_name', 200):
        on = _clean(request, 'org_name', 200)
        org = CrmOrganisation.objects.filter(name__iexact=on).first() or CrmOrganisation.objects.create(
            name=on, org_type=request.POST.get('org_type') if request.POST.get('org_type') in dict(CrmOrganisation.TYPES) else 'other')
    rid = request.POST.get('role') or ''
    role = ContactRole.objects.filter(pk=rid).first() if rid.isdigit() else None
    person = CrmPerson.objects.create(organisation=org, name=name, job_title=_clean(request, 'job_title', 100),
                                      phone=_clean(request, 'phone', 40), email=email, usual_role=role)
    return JsonResponse({'ok': True, 'url': _person_url(person)})


@login_required
@require_POST
def crm_company_create(request):
    from django.urls import reverse
    name = _clean(request, 'name', 200)
    if not name:
        return JsonResponse({'ok': False, 'error': 'Give the company a name'}, status=400)
    dup = CrmOrganisation.objects.filter(name__iexact=name).first()
    if dup and request.POST.get('force') != '1':
        return JsonResponse({'ok': False, 'duplicate': {'name': dup.name, 'url': reverse('crm_company', args=[dup.pk])}}, status=409)
    org_type = request.POST.get('org_type')
    org = CrmOrganisation.objects.create(
        name=name, org_type=org_type if org_type in dict(CrmOrganisation.TYPES) else 'other',
        phone=_clean(request, 'phone', 40), email=_clean(request, 'email', 254), town=_clean(request, 'town', 100))
    return JsonResponse({'ok': True, 'url': reverse('crm_company', args=[org.pk])})


# ── Export the (filtered or ticked) contacts ────────────────────────────────────

EXPORT_HEADERS = ['Name', 'Usual role', 'Company', 'Email', 'Phone', 'Number of projects']


def _export_rows(request):
    people = _filtered_people(request)
    ids = [i for i in (request.GET.get('ids') or '').split(',') if i.strip().isdigit()]
    if ids:
        wanted = set(int(i) for i in ids)
        people = [p for p in people if p.pk in wanted]
    return [[p.name, p.usual_role.name if p.usual_role else '', p.organisation.name if p.organisation else '',
             p.email, p.phone, p.n_projects] for p in people]


@login_required
def crm_export(request, fmt):
    import csv
    from django.http import HttpResponse
    rows = _export_rows(request)
    if fmt == 'csv':
        resp = HttpResponse(content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="contacts.csv"'
        resp.write('\ufeff')            # so Excel reads accents correctly
        w = csv.writer(resp)
        w.writerow(EXPORT_HEADERS)
        w.writerows(rows)
        return resp
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = 'Contacts'
    ws.append(EXPORT_HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(r)
    for col, width in zip('ABCDEF', (28, 18, 30, 34, 18, 20)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = 'A2'
    buf = BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="contacts.xlsx"'
    return resp
