"""Pre-install checklist pop-up on the Installation info page (superusers only for now)."""
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from .. import install_checklist as ic
from ..models import InstallChecklist, Project


def checklist_context(request, project):
    """Extra template context for install_report; empty for non-superusers."""
    if not request.user.is_superuser:
        return {}
    cl = InstallChecklist.objects.filter(project=project).first()
    answers = (cl.answers if cl else None) or {}
    sections = [{'title': t, 'items': [{'key': k, 'title': n, 'hint': h,
                                        'ok': bool((answers.get(k) or {}).get('ok')),
                                        'note': (answers.get(k) or {}).get('note', '')}
                                       for k, n, h in items]}
                for t, items in ic.SECTIONS]
    return {'cl_sections': sections, 'cl_status': ic.status(project, answers),
            'cl_updated': cl.updated_at if cl else None,
            'cl_updated_by': (cl.updated_by.get_full_name() or cl.updated_by.username) if cl and cl.updated_by else ''}


@login_required
@require_POST
def install_checklist_save(request, pk):
    if not request.user.is_superuser:
        return HttpResponseForbidden('Only superusers can use this part of the tracker for now.')
    project = get_object_or_404(Project, pk=pk)
    answers = ic.clean_answers(request.POST)
    cl, _ = InstallChecklist.objects.get_or_create(project=project)
    cl.answers = answers
    cl.updated_by = request.user
    cl.save()
    return JsonResponse({'ok': True, **ic.status(project, answers)})
