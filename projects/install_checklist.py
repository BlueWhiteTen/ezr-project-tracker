"""The pre-install checklist the office confirms before a job is installed (superusers only for now).
Answers are stored per project as {item_key: {"a": "yes" | "no" | "", "note": str}}."""
from datetime import date

WARN_DAYS = 7   # warn when the install is this close and the checklist is not complete

SECTIONS = [
    ('Access and timing', [
        ('hours', 'Start time and working hours', 'Out-of-hours or weekend work allowed?'),
        ('induction', 'Site induction and security', 'Induction needed (and when), photo ID, names submitted in advance'),
        ('certs', "Fitters' certificates", 'CSCS card or other certificates the site needs to see, and which fitters are coming'),
        ('parking', 'Parking, charges and access', 'Keys, cards, door codes, who unlocks'),
    ]),
    ('Delivery and unloading', [
        ('delivery', 'Delivery date and time slot', 'Confirmed with the customer?'),
        ('bay', 'Loading bay and vehicle restrictions', 'Size, weight, tail lift needed'),
        ('unloading', 'Unloading method', 'Forklift on site or pallet trucks, and who receives and signs'),
        ('route', 'Route to the work area', 'Lifts, stairs, door widths, and where goods are stored overnight'),
    ]),
    ('Work area', [
        ('clear', 'Area clear and ready on day one', 'Who clears it?'),
        ('floor', 'Floor and walls', 'Type and condition, floor / wall fixing allowed, who provides battens'),
        ('overhead', 'Overhead obstructions and lift access', 'Sprinklers, lights, pipework; scissor lift / MEWP allowed and able to get in'),
    ]),
    ('Safety and site rules', [
        ('noise', 'Noise, dust and fire alarm restrictions', 'Drilling times, smoke detectors / alarm issues'),
        ('permit', 'Permit to work and extra PPE', 'Anything the site requires beyond ours'),
        ('live', 'Live site / other trades', 'Other people, forklifts or trades working in the area at the same time'),
    ]),
    ('Contacts', [
        ('contact', 'Site contact', 'Name and mobile, a backup contact, and who to call if there is a problem on the day'),
    ]),
]

ITEMS = [i for _, items in SECTIONS for i in items]
KEYS = [k for k, _, _ in ITEMS]
TOTAL = len(ITEMS)


def clean_answers(post):
    """Build the stored dict from a POST: a_<key> = yes / no (or missing) and note_<key> text."""
    out = {}
    for k in KEYS:
        a = (post.get('a_' + k) or '').strip().lower()
        out[k] = {'a': a if a in ('yes', 'no') else '',
                  'note': (post.get('note_' + k) or '').strip()[:1000]}
    return out


def counts(answers):
    yes = sum(1 for k in KEYS if (answers.get(k) or {}).get('a') == 'yes')
    no = sum(1 for k in KEYS if (answers.get(k) or {}).get('a') == 'no')
    return yes, no


def status(project, answers=None):
    """yes / no / not-answered counts, a complete flag (every item answered), and a warning when the
    install is close and the checklist is not complete."""
    if answers is None:
        cl = getattr(project, 'install_checklist', None) if project and project.pk else None
        answers = (cl.answers if cl else None) or {}
    yes, no = counts(answers)
    done = yes + no
    complete = done == TOTAL
    days = None
    warn = False
    when = project.get_effective_installation_date() if project else None
    if when and getattr(project, 'installation_required', False):
        days = (when - date.today()).days
        warn = (not complete) and 0 <= days <= WARN_DAYS and project.installation_date_type != 'month'
    return {'yes': yes, 'no': no, 'done': done, 'left': TOTAL - done, 'total': TOTAL,
            'complete': complete, 'warn': warn, 'days': days}
