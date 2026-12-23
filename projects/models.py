from django.db import models
from .fields import StoredBinaryField
from django.contrib.auth.models import User


class Customer(models.Model):
    name       = models.CharField(max_length=200, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ActiveProjectManager(models.Manager):
    """Default manager for Project: hides projects that are in the recycle bin."""
    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


class Project(models.Model):
    objects     = ActiveProjectManager()
    all_objects = models.Manager()
    deleted_at  = models.DateTimeField(null=True, blank=True, db_index=True, help_text='Set when moved to the recycle bin; purged after 30 days')
    deleted_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='deleted_projects')
    STATUS_CHOICES = [
        ('enquiry',      'Enquiry'),
        ('quoted',       'Quoted'),
        ('order_received','Order Received'),
        ('processed',    'Processed'),
        ('part_delivered','Part Delivered'),
        ('completed',    'Completed'),
        ('on_hold',      'On Hold'),
        ('cancelled',    'Cancelled'),
    ]

    PAYMENT_CHOICES = [
        ('account',  'On Account'),
        ('proforma', 'Proforma'),
        ('bacs',     'BACs'),
        ('chaps',    'CHAPs'),
        ('sagepay',  'Sagepay'),
        ('paypal',   'PayPal'),
        ('cc',       'CC'),
        ('dc',       'DC'),
        ('chq',      'CHQ'),
        ('cash',     'Cash'),
        ('cod',      'COD'),
    ]

    INSTALL_DATE_TYPE = [('exact','Exact Date'),('month','Month')]
    MONTH_PART        = [('','Any'),('early','Early'),('mid','Mid'),('end','End')]

    project_name   = models.CharField(max_length=200)
    customer       = models.CharField(max_length=200)
    customer_profile = models.ForeignKey('CustomerProfile', null=True, blank=True, on_delete=models.SET_NULL, related_name='projects',
        help_text='Real link to the Customer record. The customer text field is kept in sync automatically for backward compatibility.')
    location       = models.CharField(max_length=300, blank=True)
    description    = models.CharField(max_length=300, blank=True)
    status         = models.CharField(max_length=30, choices=STATUS_CHOICES, default='enquiry')
    install_steps  = models.TextField(blank=True, help_text='Important installation steps (basic HTML from the editor) shown on the Fitting Notes page and to the fitter')
    no_customer_signature = models.BooleanField(default=False, help_text='Fitter finished the job without a customer sign-off (flag stays until cleared)')
    lost_reason    = models.TextField(blank=True, help_text='Why this didn\'t proceed — captured when marked Cancelled')
    is_blocked     = models.BooleanField(default=False, help_text='Flagged as stalled/at risk')
    blocked_reason = models.CharField(max_length=300, blank=True, help_text='Why this is blocked, e.g. waiting on customer, drawing sign-off, site not ready')
    blocked_at     = models.DateTimeField(null=True, blank=True)
    payment_method = models.CharField(max_length=20, blank=True, choices=PAYMENT_CHOICES)
    sales_order    = models.CharField(max_length=5, blank=True)
    project_number = models.PositiveIntegerField(null=True, blank=True, unique=True, db_index=True)
    drawing_number = models.CharField(max_length=100, blank=True)

    delivery_required = models.BooleanField(default=False)
    delivery_date     = models.DateField(null=True, blank=True)
    delivery_booked   = models.BooleanField(default=False)

    installation_required         = models.BooleanField(default=False)
    installation_same_as_delivery = models.BooleanField(default=False)
    installation_date_type        = models.CharField(max_length=10, choices=INSTALL_DATE_TYPE, default='exact')
    installation_date             = models.DateField(null=True, blank=True)
    installation_month            = models.CharField(max_length=7, blank=True)
    installation_month_part       = models.CharField(max_length=5, choices=MONTH_PART, blank=True, default='')
    installation_booked           = models.BooleanField(default=False)

    rams_required = models.BooleanField(default=False)
    rams_sent     = models.BooleanField(default=False)

    assigned_to    = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='assigned_projects')
    notes          = models.TextField(blank=True)
    created_by     = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_projects')
    addr_line1    = models.CharField(max_length=200, blank=True)
    addr_line2    = models.CharField(max_length=200, blank=True)
    addr_city     = models.CharField(max_length=100, blank=True)
    addr_county   = models.CharField(max_length=100, blank=True)
    addr_postcode = models.CharField(max_length=20, blank=True)
    addr_country  = models.CharField(max_length=60, blank=True, default='United Kingdom')
    addr_fao      = models.CharField(max_length=200, blank=True)
    addr_phone    = models.CharField(max_length=30, blank=True)
    addr_access   = models.TextField(blank=True, help_text='Delivery access details — notes for the driver/site (opening hours, gate codes, vehicle limits, etc.)')
    last_edited_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='edited_projects')
    created_at     = models.DateTimeField(auto_now_add=True)
    updated_at     = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        # Keep the legacy customer text field in sync with the real link,
        # so every existing template/report/search that reads .customer as
        # text keeps working unchanged.
        if self.customer_profile_id and self.customer_profile.name:
            self.customer = self.customer_profile.name
        super().save(*args, **kwargs)

    def __str__(self):
        return self.project_name

    def get_effective_installation_date(self):
        if not self.installation_required:
            return None
        if self.installation_same_as_delivery:
            return self.delivery_date
        if self.installation_date_type == 'exact':
            return self.installation_date
        if self.installation_date_type == 'month' and self.installation_month:
            import calendar
            from datetime import date
            y, m = map(int, self.installation_month.split('-'))
            if self.installation_month_part == 'mid':
                return date(y, m, 15)
            elif self.installation_month_part == 'end':
                return date(y, m, calendar.monthrange(y, m)[1])
            else:
                return date(y, m, 1)
        return None

    ORDER_STATUSES = ('order_received', 'processed', 'part_delivered', 'completed')

    @property
    def is_order(self):
        """True once the project has progressed to Order Received or later
        (including completed). Cancelled never counts as an order."""
        return self.status in self.ORDER_STATUSES

    @property
    def accepted_cost(self):
        """Return the accepted costing option, or None."""
        return self.costs.filter(is_accepted=True).first()

    @property
    def cost(self):
        """Backward-compat: return the first/accepted cost option.
        Replaces the old OneToOne accessor."""
        return self.accepted_cost or self.costs.first()

    def get_traffic_light(self):
        from datetime import date
        if self.status in ('completed', 'on_hold', 'cancelled'):
            return 'done'
        d = self.get_effective_installation_date()
        if not d:
            d = self.delivery_date if self.delivery_required else None
        if not d:
            return 'tbc'
        days = (d - date.today()).days
        if days <= 15:
            return 'red'
        elif days <= 30:
            return 'yellow'
        return 'green'

    def is_overdue(self):
        from datetime import date
        if self.status in ('completed', 'on_hold', 'cancelled'):
            return False
        today = date.today()
        if self.delivery_required and self.delivery_date and self.delivery_date < today:
            return True
        inst = self.get_effective_installation_date()
        if inst and inst < today:
            return True
        return False


class ProjectLog(models.Model):
    project   = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='logs')
    user      = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    field     = models.CharField(max_length=100)
    old_value = models.TextField(blank=True)
    new_value = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.project} — {self.field}"


class Comment(models.Model):
    project   = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='comments')
    user      = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    text      = models.TextField()
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['timestamp']

    def __str__(self):
        return f"{self.project} — comment by {self.user}"



def _quote_plain(text):
    import re as _re, html as _html
    return _html.unescape(_re.sub(r'<[^>]+>', '', text or '')).strip()


def _quote_info(msg, author_user):
    """What a quoted message looks like inside a reply (None if no quote)."""
    if msg is None or msg.is_deleted:
        # A deleted message disappears from any reply that quoted it.
        return None
    name = author_user.get_full_name() or author_user.username
    if msg.is_deleted:
        snip = 'Original message was deleted'
    else:
        snip = _quote_plain(msg.text)
        if not snip:
            snip = ('\U0001F4C4 ' + (msg.file_name or 'PDF')) if msg.photo_mime == 'application/pdf' else '\U0001F4F7 Photo'
        if len(snip) > 90:
            snip = snip[:90].rstrip() + '\u2026'
    return {'id': msg.pk, 'author': name, 'author_id': author_user.pk, 'snippet': snip, 'deleted': msg.is_deleted}


class Message(models.Model):
    sender    = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sent_messages')
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name='received_messages')
    text      = models.TextField(blank=True)
    photo_data = StoredBinaryField(null=True, blank=True)
    photo_mime = models.CharField(max_length=100, blank=True)
    file_name = models.CharField(max_length=200, blank=True)
    thumbs_up_by = models.ManyToManyField(User, related_name='thumbs_up_messages', blank=True)
    read      = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False)
    reply_to  = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='replies')
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['timestamp']

    @property
    def quote_info(self):
        return _quote_info(self.reply_to, self.reply_to.sender) if self.reply_to_id else None

    @property
    def as_quote(self):
        return _quote_info(self, self.sender)

    def __str__(self):
        return f"{self.sender} → {self.recipient}: {self.text[:40]}"


class Notification(models.Model):
    TYPES = [
        ('tag',      'Tagged in comment'),
        ('message',  'New message'),
        ('reminder', 'Reminder'),
        ('quote_accepted', 'Quote accepted online'),
        ('todo',     'Shared to-do'),
    ]
    user      = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    type      = models.CharField(max_length=20, choices=TYPES)
    text      = models.CharField(max_length=300)
    link      = models.CharField(max_length=200, blank=True)
    read      = models.BooleanField(default=False)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']


class Reminder(models.Model):
    project     = models.ForeignKey(Project, null=True, blank=True, on_delete=models.CASCADE, related_name='reminders')
    event       = models.ForeignKey('CalendarEvent', null=True, blank=True, on_delete=models.CASCADE, related_name='reminders')
    notify_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reminders')
    created_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='reminders_created')
    message     = models.CharField(max_length=300)
    url         = models.CharField(max_length=200, blank=True, help_text='Where the reminder links to when it is not a project or event (e.g. a CRM person)')
    remind_at   = models.DateTimeField()
    sent        = models.BooleanField(default=False)
    dismissed   = models.BooleanField(default=False)
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['remind_at']

    def __str__(self):
        return f"Reminder for {self.notify_user} at {self.remind_at}"

    @property
    def link(self):
        if self.url:
            return self.url
        if self.project_id:
            return f'/project/{self.project_id}/edit/'
        if self.event_id:
            d = self.event.date
            return f'/calendar/?year={d.year}&month={d.month}'
        return '/'

    @property
    def source(self):
        if self.project_id:
            return self.project.project_name
        if self.url:
            return '👥 Contacts'
        return '📅 Calendar'


class TodoItem(models.Model):
    """A personal to-do item — private to each user, shown on the Home page."""
    user       = models.ForeignKey(User, on_delete=models.CASCADE, related_name='todo_items')
    text       = models.CharField(max_length=300)
    is_done    = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    due_date   = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Sharing: a shared item is a copy of the owner's item for each colleague, so
    # everyone ticks their own. shared_from points at the owner's original.
    shared_from = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='shared_copies')
    shared_by   = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='todo_items_shared')

    class Meta:
        ordering = ['is_done', 'sort_order', 'created_at']

    @property
    def due_info(self):
        """Urgency of the 'do by' date: level is none/done/overdue/today/soon/later."""
        if not self.due_date:
            return {'level': 'none', 'label': ''}
        if self.is_done:
            return {'level': 'done', 'label': ''}
        from django.utils import timezone as _tz
        days = (self.due_date - _tz.localdate()).days
        if days < 0:
            n = -days
            return {'level': 'overdue', 'label': f"overdue by {n} day{'s' if n != 1 else ''}"}
        if days == 0:
            return {'level': 'today', 'label': 'due today'}
        if days == 1:
            return {'level': 'soon', 'label': 'due tomorrow'}
        return {'level': 'later', 'label': f'in {days} days'}

    def __str__(self):
        return self.text[:60]


class TeamMessage(models.Model):
    user      = models.ForeignKey(User, on_delete=models.CASCADE, related_name='team_messages')
    text      = models.TextField(blank=True)
    photo_data = StoredBinaryField(null=True, blank=True)
    photo_mime = models.CharField(max_length=100, blank=True)
    file_name = models.CharField(max_length=200, blank=True)
    thumbs_up_by = models.ManyToManyField(User, related_name='thumbs_up_team_messages', blank=True)
    is_deleted = models.BooleanField(default=False)
    reply_to  = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='replies')
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['timestamp']

    @property
    def quote_info(self):
        return _quote_info(self.reply_to, self.reply_to.user) if self.reply_to_id else None

    @property
    def as_quote(self):
        return _quote_info(self, self.user)

    def __str__(self):
        return f"{self.user}: {self.text[:40]}"


class StaffProfile(models.Model):
    COLOUR_CHOICES = [
        ('#d4700a', 'Orange'),
        ('#2563eb', 'Blue'),
        ('#16a34a', 'Green'),
        ('#9333ea', 'Purple'),
        ('#dc2626', 'Red'),
        ('#0891b2', 'Cyan'),
        ('#ca8a04', 'Yellow'),
        ('#be185d', 'Pink'),
        ('#0f766e', 'Teal'),
        ('#1d4ed8', 'Dark Blue'),
        ('#7c3aed', 'Violet'),
        ('#b45309', 'Brown'),
        ('#374151', 'Slate'),
        ('#db2777', 'Fuchsia'),
        ('#059669', 'Emerald'),
        ('#9f1239', 'Rose'),
    ]
    user   = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    role   = models.CharField(max_length=100, blank=True)
    phone  = models.CharField(max_length=20, blank=True)
    bio    = models.TextField(blank=True)
    colour = models.CharField(max_length=7, blank=True, help_text='Hex colour for avatar')
    can_view_reports = models.BooleanField(default=False, help_text='Can view Sales Summary and Daily Accounts Report, independent of Staff status')
    THEME_CHOICES = [
        ('default', 'Default'),
        ('works_order', 'Works Order'),
        ('site_signage', 'Site Signage'),
        ('ledger', 'Ledger'),
        ('ops_console', 'Ops Console'),
    ]
    theme = models.CharField(max_length=20, choices=THEME_CHOICES, default='default', help_text='Personal visual style — set on your own profile')
    home_layout = models.JSONField(default=dict, blank=True, help_text='Home page: personal box order and hidden boxes')
    show_completed = models.BooleanField(default=True, help_text='Dashboard: include completed projects in the list (each person chooses for themselves)')

    def __str__(self):
        return f"{self.user.get_full_name()} — {self.role}"


class LeaveRequest(models.Model):
    HALF_CHOICES = [
        ('full',      'Full Day'),
        ('morning',   'Morning'),
        ('afternoon', 'Afternoon'),
    ]
    user      = models.ForeignKey(User, on_delete=models.CASCADE, related_name='leave_requests')
    date      = models.DateField()
    half_day  = models.CharField(max_length=10, choices=HALF_CHOICES, default='full')
    note      = models.CharField(max_length=200, blank=True)
    added_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='leave_added')
    created_at= models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date']
        unique_together = [['user', 'date', 'half_day']]

    def __str__(self):
        return f"{self.user.get_full_name()} — {self.date} ({self.half_day})"


class InstallationReport(models.Model):
    project        = models.OneToOneField(Project, on_delete=models.CASCADE, related_name='install_report')
    notes          = models.TextField(blank=True)
    issues         = models.TextField(blank=True)
    job_tasks      = models.TextField(blank=True, help_text='Schedule of works / job tasks for satisfaction note')
    fitting_crew        = models.CharField(max_length=300, blank=True)
    fitting_crew_phone  = models.CharField(max_length=100, blank=True)
    site_contact   = models.CharField(max_length=200, blank=True)
    contact_number = models.CharField(max_length=50, blank=True)
    site_cleared   = models.BooleanField(null=True, blank=True)
    site_cleared_notes = models.TextField(blank=True)
    work_completed = models.BooleanField(null=True, blank=True)
    work_completed_notes = models.TextField(blank=True)
    return_visit_required = models.BooleanField(null=True, blank=True)
    created_by     = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at     = models.DateTimeField(auto_now_add=True)
    updated_at     = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Report — {self.project}"


class InstallChecklist(models.Model):
    """Pre-install checklist confirmed by the office (see install_checklist.py)."""
    project    = models.OneToOneField(Project, on_delete=models.CASCADE, related_name='install_checklist')
    answers    = models.JSONField(default=dict, blank=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Install checklist — {self.project}"


class PhotoGroup(models.Model):
    """A filter on the photo library (Type, Upright colour, ...). 'type' is the main category the
    others depend on; superusers can add and rename the rest."""
    key        = models.CharField(max_length=20, unique=True)
    label      = models.CharField(max_length=60)
    sort_order = models.PositiveIntegerField(default=0)
    is_type    = models.BooleanField(default=False)

    class Meta:
        ordering = ['sort_order', 'pk']

    def __str__(self):
        return self.label


class PhotoCategory(models.Model):
    """One choice in a photo filter. Rows whose dimension is the 'type' group are the main categories
    (Trimline, Longspan, ...); rows in other groups are sub-choices that become available for the
    main categories listed in `types`. `dimension` holds the PhotoGroup key."""
    dimension  = models.CharField(max_length=20)
    name       = models.CharField(max_length=100)
    sort_order = models.PositiveIntegerField(default=0)
    types      = models.ManyToManyField('self', symmetrical=False, blank=True, related_name='options',
                                        limit_choices_to={'dimension': 'type'})

    class Meta:
        ordering = ['dimension', 'sort_order', 'name']
        unique_together = [('dimension', 'name')]

    def __str__(self):
        return f'{self.dimension}: {self.name}'


class ReportPhoto(models.Model):
    report    = models.ForeignKey(InstallationReport, on_delete=models.CASCADE, related_name='photos')
    image     = models.ImageField(upload_to='report_photos/', null=True, blank=True)
    file_data = StoredBinaryField(null=True, blank=True)
    file_mime = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    caption   = models.CharField(max_length=200, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    fitter_link = models.ForeignKey('FitterLink', null=True, blank=True, on_delete=models.SET_NULL, related_name='photos')
    categories = models.ManyToManyField('PhotoCategory', blank=True, related_name='report_photos')

    @property
    def thumb_url(self):
        return f'/report/photo/{self.pk}/thumb/'

    @property
    def file_url(self):
        return f'/report/photo/{self.pk}/file/'

    @property
    def folder_label(self):
        return ''


class BulkPhoto(models.Model):
    """A photo uploaded in bulk that is not linked to a project yet (sorted later)."""
    file_data = StoredBinaryField(null=True, blank=True)
    file_mime = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    folder = models.CharField(max_length=500, blank=True, help_text='Folder the photo was in on the uploader\'s computer')
    file_size = models.PositiveBigIntegerField(default=0)
    caption = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    categories = models.ManyToManyField('PhotoCategory', blank=True, related_name='bulk_photos')
    kind = models.CharField(max_length=10, default='bulk', db_index=True,
                            help_text="'bulk' = waiting to be sorted; 'various' = permanent Various photos folder")

    class Meta:
        ordering = ['folder', 'file_original_name', 'pk']

    @property
    def thumb_url(self):
        return f'/bulk-photo/{self.pk}/thumb/'

    @property
    def file_url(self):
        return f'/bulk-photo/{self.pk}/file/'

    @property
    def folder_label(self):
        return self.folder


class SurveyPhoto(models.Model):
    project   = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='survey_photos')
    file_data = StoredBinaryField(null=True, blank=True)
    file_mime = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at']

    @property
    def is_video(self):
        return (self.file_mime or '').lower().startswith('video/')


class SatisfactionNote(models.Model):
    report    = models.ForeignKey(InstallationReport, on_delete=models.CASCADE, related_name='satisfaction_notes')
    file      = models.FileField(upload_to='satisfaction_notes/', null=True, blank=True)
    file_data = StoredBinaryField(null=True, blank=True)
    file_mime = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    caption   = models.CharField(max_length=200, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_pdf(self):
        return (self.file_mime or '').lower() == 'application/pdf' or (self.file_original_name or '').lower().endswith('.pdf')


class CustomerProfile(models.Model):
    name         = models.CharField(max_length=200, help_text='Not required to be unique — imports may intentionally create duplicates to be reconciled by hand')
    is_active    = models.BooleanField(default=True)
    account_number = models.CharField(max_length=100, blank=True, help_text='Sage customer account reference')
    contact_name = models.CharField(max_length=200, blank=True)
    email        = models.EmailField(blank=True)
    email2       = models.EmailField(blank=True)
    email3       = models.EmailField(blank=True)
    phone        = models.CharField(max_length=30, blank=True)
    vat_number   = models.CharField(max_length=40, blank=True)
    company_reg_number = models.CharField(max_length=40, blank=True)
    eori_number  = models.CharField(max_length=40, blank=True)
    address_line1  = models.CharField(max_length=200, blank=True)
    address_line2  = models.CharField(max_length=200, blank=True)
    town           = models.CharField(max_length=100, blank=True)
    county         = models.CharField(max_length=100, blank=True)
    postcode       = models.CharField(max_length=20, blank=True)
    country        = models.CharField(max_length=60, blank=True, default='United Kingdom')
    address      = models.TextField(blank=True)
    notes            = models.TextField(blank=True)
    important_notes  = models.TextField(blank=True)
    recommended_markup = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, help_text='Recommended markup % — shown as a reference when costing a job for this customer')
    recommended_payment_terms = models.CharField(max_length=100, blank=True, help_text='e.g. 30 days, Pro forma, 50% deposit')
    currency         = models.CharField(max_length=10, blank=True, help_text='e.g. GBP, EUR, USD')
    aliases          = models.TextField(blank=True, help_text='Other names this customer is known by, one per line')
    parent           = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='branches',
                                         help_text='Set when this record is a branch (own name, address and Sage account) of a main customer')
    created_at       = models.DateTimeField(auto_now_add=True)
    updated_at       = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    def alias_list(self):
        return [a.strip() for a in (self.aliases or '').splitlines() if a.strip()]


class CustomerContact(models.Model):
    """A named contact at a customer — a customer can have several (site
    contact, procurement, regional manager, etc.), each independent."""
    customer   = models.ForeignKey(CustomerProfile, on_delete=models.CASCADE, related_name='contacts')
    name       = models.CharField(max_length=200)
    role       = models.CharField(max_length=100, blank=True)
    phone      = models.CharField(max_length=30, blank=True)
    email      = models.EmailField(blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'created_at']

    def __str__(self):
        return f"{self.name} ({self.role})" if self.role else self.name


class CustomerNote(models.Model):
    """Account-level relationship notes — separate from project notes,
    since these are about the customer relationship generally, not any
    one job (e.g. 'prefers email over calls', 'slow to approve drawings')."""
    customer   = models.ForeignKey(CustomerProfile, on_delete=models.CASCADE, related_name='relationship_notes')
    text       = models.TextField()
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.text[:60]


class ProjectManualPO(models.Model):
    """A manually-noted supplier/PO reference on a project — since real POs
    are now raised directly in Sage, this is just a quick reference so
    staff can see at a glance which supplier/PO a job went through,
    without the app needing to track the PO itself."""
    project    = models.ForeignKey('Project', on_delete=models.CASCADE, related_name='manual_pos')
    supplier   = models.CharField(max_length=200, blank=True)
    po_number  = models.CharField(max_length=100, blank=True)
    date_ordered = models.DateField(null=True, blank=True)
    date_delivery = models.DateField(null=True, blank=True, help_text='Date to be delivered')
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'created_at']

    def __str__(self):
        return f"{self.po_number} — {self.supplier}"


class CustomerDeliveryAddress(models.Model):
    """A delivery/site address for a customer — builds up automatically
    from the Delivery Address entered on that customer's projects, one
    entry per distinct address, and can also be added or edited by hand
    directly from the customer's page."""
    customer       = models.ForeignKey(CustomerProfile, on_delete=models.CASCADE, related_name='delivery_addresses')
    source_project = models.ForeignKey('Project', null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                        help_text='The project this address was first captured from, if any')
    line1          = models.CharField(max_length=200, blank=True)
    line2          = models.CharField(max_length=200, blank=True)
    city           = models.CharField(max_length=100, blank=True)
    county         = models.CharField(max_length=100, blank=True)
    postcode       = models.CharField(max_length=20, blank=True)
    country        = models.CharField(max_length=60, blank=True, default='United Kingdom')
    fao            = models.CharField(max_length=200, blank=True)
    phone          = models.CharField(max_length=30, blank=True)
    sort_order     = models.PositiveIntegerField(default=0)
    created_at     = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'created_at']

    def __str__(self):
        return f"{self.line1}, {self.postcode}" if self.line1 else (self.postcode or 'Address')


class Supplier(models.Model):
    name           = models.CharField(max_length=200, unique=True)
    contact_name   = models.CharField(max_length=200, blank=True)
    email          = models.EmailField(blank=True)
    phone          = models.CharField(max_length=30, blank=True)
    address_line1  = models.CharField(max_length=200, blank=True)
    address_line2  = models.CharField(max_length=200, blank=True)
    town           = models.CharField(max_length=100, blank=True)
    county         = models.CharField(max_length=100, blank=True)
    postcode       = models.CharField(max_length=20, blank=True)
    address        = models.TextField(blank=True)   # legacy / combined
    account_number = models.CharField(max_length=100, blank=True)
    payment_terms  = models.CharField(max_length=100, blank=True)   # e.g. "30 days"
    lead_time_days = models.PositiveIntegerField(default=0)
    notes          = models.TextField(blank=True)
    created_at     = models.DateTimeField(auto_now_add=True)
    updated_at     = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def save(self, *args, **kwargs):
        if not self.account_number and self.name:
            # First 4 letters (A-Z only) uppercased + sequential 3-digit suffix
            prefix = ''.join(c for c in self.name.upper() if c.isalpha())[:4]
            if not prefix:
                prefix = 'XXXX'
            existing = Supplier.objects.filter(account_number__startswith=prefix)
            if self.pk:
                existing = existing.exclude(pk=self.pk)
            n = 1
            used = set()
            for s in existing:
                suffix = s.account_number[len(prefix):]
                if suffix.isdigit():
                    used.add(int(suffix))
            while n in used:
                n += 1
            self.account_number = f'{prefix}{n:03d}'
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class SupplierContact(models.Model):
    """A named contact at a supplier — same pattern as CustomerContact."""
    supplier   = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name='contacts')
    name       = models.CharField(max_length=200)
    role       = models.CharField(max_length=100, blank=True)
    phone      = models.CharField(max_length=30, blank=True)
    email      = models.EmailField(blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'created_at']

    def __str__(self):
        return f"{self.name} ({self.role})" if self.role else self.name


class ProjectDocument(models.Model):
    DOC_TYPES = [
        ('drawing',      'Drawing'),
        ('quote',        'Quote'),
        ('supplier_quote', "Supplier's quote"),
        ('contract',     'Contract'),
        ('risk_assessment', 'Risk Assessment'),
        ('method_statement', 'Method Statement'),
        ('rams',         'RAMS (old, combined)'),
        ('survey',       'Survey'),
        ('photo',        'Photo'),
        ('email',        'Email'),
        ('other',        'Other'),
    ]
    project      = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='documents')
    file         = models.FileField(upload_to='project_docs/', null=True, blank=True)
    # DB storage for production (no filesystem needed)
    file_data    = StoredBinaryField(null=True, blank=True)
    file_mime    = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    name         = models.CharField(max_length=200)
    doc_type     = models.CharField(max_length=20, choices=DOC_TYPES, default='other')
    uploaded_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_at  = models.DateTimeField(auto_now_add=True)
    notes        = models.CharField(max_length=300, blank=True)
    # set on files that came out of a dropped email, so they stay connected to it (deleted with it)
    from_email   = models.ForeignKey('ProjectEmail', null=True, blank=True, on_delete=models.CASCADE, related_name='attachment_docs')

    class Meta:
        ordering = ['-uploaded_at']

    def __str__(self):
        return f"{self.name} — {self.project}"


class SupplierDocument(models.Model):
    DOC_TYPES = [
        ('price_list', 'Price List'),
        ('brochure',   'Brochure'),
        ('other',      'Other'),
    ]
    supplier     = models.ForeignKey('Supplier', on_delete=models.CASCADE, related_name='documents')
    file_data    = StoredBinaryField(null=True, blank=True)
    file_mime    = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    name         = models.CharField(max_length=200)
    doc_type     = models.CharField(max_length=20, choices=DOC_TYPES, default='price_list')
    year         = models.PositiveIntegerField(null=True, blank=True, help_text='Year this price list/brochure applies to, if relevant')
    uploaded_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_at  = models.DateTimeField(auto_now_add=True)
    notes        = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['-uploaded_at']

    def __str__(self):
        return f"{self.name} — {self.supplier}"


class Product(models.Model):
    CATEGORY_CHOICES = [
        ('1', '1 Discontinued'),
        ('2', '2 Board'),
        ('3', '3 Type 1'),
        ('4', '4 Trimline'),
        ('5', '5 Type 1 & Trimline common'),
        ('6', '6 AR Longspan'),
        ('7', '7 AR Pallet Rack'),
        ('8', '8 Misc Fixings'),
        ('9', '9 JWW products'),
        ('10', '10 Wire & Mesh'),
        ('11', '11 Misc Metal'),
        ('12', '12 Ladders & Steps'),
        ('13', '13 Lockers & Cupboards'),
        ('14', '14 Box & Bin - Plastic'),
        ('15', '15 Box & Bin - Cardboard'),
        ('16', '16 Misc Out Sourced'),
        ('17', '17 Misc Non Product Item'),
        ('18', '18 Written Off'),
    ]
    is_active          = models.BooleanField(default=True)
    code               = models.CharField(max_length=100, unique=True)
    description        = models.CharField(max_length=300)
    category           = models.CharField(max_length=2, choices=CATEGORY_CHOICES, blank=True)
    quantity           = models.DecimalField(max_digits=10, decimal_places=2, default=0)  # In Stock
    qty_allocated      = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    qty_on_order       = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    reorder_level      = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    reorder_qty        = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    free_stock         = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    sales_price        = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    cost_price         = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    weight             = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, help_text='kg, used for delivery weight estimates')
    preferred_supplier = models.ForeignKey('Supplier', null=True, blank=True, on_delete=models.SET_NULL, related_name='products')
    updated_at         = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f"{self.code} — {self.description}"


class PickingList(models.Model):
    STATUS_CHOICES = [
        ('draft',      'Draft'),
        ('ready',      'Ready to Pick'),
        ('picked',     'Picked'),
        ('dispatched', 'Dispatched'),
    ]
    project    = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='picking_lists')
    status     = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    notes      = models.TextField(blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='picking_lists_created')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    allocated     = models.BooleanField(default=False)
    allocated_at  = models.DateTimeField(null=True, blank=True)
    allocated_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='picking_lists_allocated')
    templates_used = models.ManyToManyField('PickingTemplate', blank=True, related_name='used_in_picking_lists')

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"PL-{self.pk} — {self.project}"


class PickingListItem(models.Model):
    ITEM_TYPES = [
        ('stock',   'Stock Item'),
        ('ns',      'Non-Stock Item'),
        ('message', 'Message / Note'),
    ]
    picking_list = models.ForeignKey(PickingList, on_delete=models.CASCADE, related_name='items')
    item_type    = models.CharField(max_length=10, choices=ITEM_TYPES, default='stock')
    product      = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='picking_items', null=True, blank=True)
    ns_description = models.CharField(max_length=300, blank=True)  # for NS items
    message      = models.CharField(max_length=500, blank=True)    # for message lines
    quantity     = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    picked       = models.BooleanField(default=False)
    sort_order   = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'id']

    def __str__(self):
        if self.item_type == 'stock':
            return f"{self.product.code} x{self.quantity}"
        elif self.item_type == 'ns':
            return f"NS: {self.ns_description} x{self.quantity}"
        return f"MSG: {self.message}"


class PickingTemplate(models.Model):
    name       = models.CharField(max_length=200)
    customer   = models.CharField(max_length=200, blank=True)
    notes      = models.TextField(blank=True)
    price      = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text='Set manually — templates often include bespoke items, so this is not auto-summed from Stock prices')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class PickingTemplateItem(models.Model):
    ITEM_TYPES = [
        ('stock',   'Stock Item'),
        ('ns',      'Non-Stock Item'),
        ('message', 'Message / Note'),
    ]
    template      = models.ForeignKey(PickingTemplate, on_delete=models.CASCADE, related_name='items')
    item_type     = models.CharField(max_length=10, choices=ITEM_TYPES, default='stock')
    product       = models.ForeignKey(Product, on_delete=models.PROTECT, null=True, blank=True, related_name='template_items')
    ns_description= models.CharField(max_length=300, blank=True)
    message       = models.CharField(max_length=500, blank=True)
    quantity      = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    sort_order    = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'id']


class MaterialPrice(models.Model):
    """Configurable material prices (chipboard, melamine per sq ft)"""
    name       = models.CharField(max_length=100, unique=True)
    price_per_sqft = models.DecimalField(max_digits=8, decimal_places=4)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)

    def __str__(self):
        return f"{self.name}: £{self.price_per_sqft}/sqft"


class ExchangeRate(models.Model):
    """Manually-maintained currency-to-GBP rates, used for valuing Goods In
    Transit held in a foreign currency. Checked and updated by hand, same as
    the 'Check exchange rate' step on the old stock valuation spreadsheet."""
    CURRENCY_CHOICES = [('CAD', 'Canadian Dollar'), ('EUR', 'Euro'), ('USD', 'US Dollar')]
    currency   = models.CharField(max_length=3, choices=CURRENCY_CHOICES, unique=True)
    rate_to_gbp = models.DecimalField(max_digits=10, decimal_places=6, help_text='1 unit of this currency = this many GBP')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)

    def __str__(self):
        return f"{self.currency}: {self.rate_to_gbp} GBP"


class GoodsInTransit(models.Model):
    """Stock that's been ordered/invoiced but not yet received into the
    warehouse — entered by hand against the supplier invoice, same as the
    'CANADA GIT' section on the old stock valuation spreadsheet."""
    CURRENCY_CHOICES = [('CAD', 'Canadian Dollar'), ('EUR', 'Euro'), ('USD', 'US Dollar')]
    reference  = models.CharField(max_length=100, help_text='e.g. invoice number IV-141486')
    currency   = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default='CAD')
    value      = models.DecimalField(max_digits=12, decimal_places=2)
    note       = models.CharField(max_length=200, blank=True)
    added_at   = models.DateTimeField(auto_now_add=True)
    added_by   = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)

    def __str__(self):
        return f"{self.reference}: {self.currency} {self.value}"


class StockValuationItem(models.Model):
    """One line of the warehouse stock valuation — imported from the stock
    valuation spreadsheet (not live Stock data), so this reflects the
    figures actually used to value the warehouse, same as the spreadsheet.
    Re-imported wholesale each time the spreadsheet is refreshed."""
    CATEGORY_CHOICES = [('board_stock', 'Board Stock'), ('non_stock', 'Non Stock (delivered)')]
    description   = models.CharField(max_length=200)
    category      = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='board_stock')
    linked_product = models.ForeignKey('Product', null=True, blank=True, on_delete=models.SET_NULL, help_text='When set, Quantity is pulled live from this Stock item instead of the imported snapshot value')
    date_changed  = models.CharField(max_length=60, blank=True, help_text='When this price was last changed/checked, as recorded on the spreadsheet')
    po_reference  = models.CharField(max_length=100, blank=True, help_text='The PO that last changed this price')
    quantity      = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cost_gbp      = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    cost_eur      = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    cost_cad      = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    cost_usd      = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    total_gbp     = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True, help_text='Total as recorded on the spreadsheet — 0/blank for non-GBP items whose conversion is computed live instead')
    imported_at   = models.DateTimeField(auto_now_add=True)

    @property
    def live_quantity(self):
        """Quantity from the live Stock item if linked, else the static
        imported figure."""
        if self.linked_product:
            return self.linked_product.quantity
        return self.quantity

    @property
    def native_currency(self):
        """Which currency this item's cost is actually recorded in — the
        spreadsheet's own 'Total £' is only reliable for GBP-native items."""
        if self.cost_gbp is not None:
            return 'GBP'
        if self.cost_cad is not None:
            return 'CAD'
        if self.cost_eur is not None:
            return 'EUR'
        if self.cost_usd is not None:
            return 'USD'
        return None

    @property
    def native_cost(self):
        return {'GBP': self.cost_gbp, 'CAD': self.cost_cad, 'EUR': self.cost_eur, 'USD': self.cost_usd}.get(self.native_currency)

    def __str__(self):
        return self.description


class FittingCrew(models.Model):
    name  = models.CharField(max_length=200)
    phone = models.CharField(max_length=50, blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f"{self.name} {self.phone}".strip()


class UprightAccessory(models.Model):
    """Per-upright accessories (e.g. SM footplates, top caps) that auto-calculate from frame counts."""
    name        = models.CharField(max_length=100)
    code        = models.CharField(max_length=50, blank=True)
    unit_price  = models.DecimalField(max_digits=8, decimal_places=4, default=0)
    is_active   = models.BooleanField(default=True)
    sort_order  = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class AccessoryOverride(models.Model):
    cost        = models.ForeignKey('ProjectCost', on_delete=models.CASCADE, related_name='acc_overrides')
    accessory   = models.ForeignKey('UprightAccessory', on_delete=models.CASCADE)
    override_qty = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        unique_together = ('cost', 'accessory')


class RealCostManager(models.Manager):
    """Default manager for ProjectCost: hides the temporary working copies ("drafts")
    the costing page edits, so every other screen only ever sees saved costings."""
    def get_queryset(self):
        return super().get_queryset().filter(draft_of__isnull=True)


class ProjectCost(models.Model):
    # Costing page edits happen on a throw-away copy; clicking Save copies it onto the real
    # option. draft_of is set only on those copies.
    draft_of    = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='drafts')
    objects     = RealCostManager()
    all_objects = models.Manager()
    project     = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='costs')
    label       = models.CharField(max_length=100, default='Option A')
    is_accepted = models.BooleanField(default=False)
    accepted_online     = models.BooleanField(default=False, help_text='Accepted via the customer-facing share link, rather than by staff internally')
    accepted_by_name    = models.CharField(max_length=200, blank=True, help_text='Name and role entered when accepting online')
    accepted_ip         = models.GenericIPAddressField(null=True, blank=True)
    accepted_online_at  = models.DateTimeField(null=True, blank=True)
    order       = models.PositiveSmallIntegerField(default=0)
    wall_fixings         = models.PositiveIntegerField(default=0)
    back_to_back_fixings = models.PositiveIntegerField(default=0)
    mobile_base_sets     = models.PositiveIntegerField(default=0)
    markup      = models.DecimalField(max_digits=6, decimal_places=2, default=50)
    labour      = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    delivery    = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    notes       = models.TextField(blank=True)
    updated_at  = models.DateTimeField(auto_now=True)
    updated_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    accessories = models.ManyToManyField('UprightAccessory', blank=True)

    class Meta:
        ordering = ['order', 'id']

    def __str__(self):
        return f"{self.label} — {self.project}"


class ProjectCostLine(models.Model):
    LINE_TYPES = [
        ('frame',   'Frame'),
        ('shelf',   'Shelf'),
        ('stock',   'Stock Item'),
        ('ns',      'Non-Stock'),
        ('inhang',  'In. Hanging'),
        ('outhang', 'Out. Hanging'),
        ('wipe',    'Wipe Board'),
        ('mesh',    'Mesh Panel'),
        ('loadsign','Load Sign'),
        ('toptie',  'Top Tie'),
        ('beams',   'Beams'),
        ('extras',  'Extras'),
        ('ls_frame','LS Frame'),
        ('ls_shelf','LS Shelf'),
        ('ls_trolley','LS Trolley'),
        ('template', 'Picking Template'),
    ]
    PRODUCT_LINES = [
        ('trimline', 'Trimline'),
        ('longspan', 'Longspan'),
    ]
    cost       = models.ForeignKey(ProjectCost, on_delete=models.CASCADE, related_name='lines')
    line_type  = models.CharField(max_length=12, choices=LINE_TYPES)
    product_line = models.CharField(max_length=10, choices=PRODUCT_LINES, default='trimline')
    description= models.CharField(max_length=300)
    # Frame/shelf specifics
    size       = models.CharField(max_length=50, blank=True)   # e.g. '120" x 24"'
    melamine   = models.BooleanField(default=False)             # shelf: chipboard or melamine
    no_deck    = models.BooleanField(default=False)             # shelf: no board at all — mesh/FR MDF/steel deck to be sourced separately
    # Stock link
    product    = models.ForeignKey(Product, null=True, blank=True, on_delete=models.SET_NULL)
    # Picking Template link — set when line_type='template', used to expand
    # into real picking-list items when the picking list is generated.
    picking_template = models.ForeignKey('PickingTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='cost_lines')
    # Pricing
    quantity   = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_cost  = models.DecimalField(max_digits=10, decimal_places=4, default=0)
    sort_order = models.PositiveIntegerField(default=0)
    # Only set on lines of a draft copy: the id of the saved line it was copied from
    source_line_id = models.IntegerField(null=True, blank=True)

    class Meta:
        ordering = ['sort_order', 'id']

    @property
    def line_total(self):
        return float(self.quantity) * float(self.unit_cost)


class PurchaseOrder(models.Model):
    STATUS_CHOICES = [
        ('draft',     'Draft'),
        ('sent',      'Sent'),
        ('confirmed', 'Confirmed'),
        ('part_received', 'Partially Received'),
        ('received',  'Received'),
        ('cancelled', 'Cancelled'),
    ]
    po_number      = models.CharField(max_length=30, unique=True, blank=True)
    supplier       = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='purchase_orders')
    project        = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL, related_name='purchase_orders')
    status         = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    order_date     = models.DateField(null=True, blank=True)
    expected_date  = models.DateField(null=True, blank=True)  # "Required Delivery" — what we asked for
    quote_number   = models.CharField(max_length=100, blank=True)  # supplier's quote ref, shown on printout
    acknowledged_date = models.DateField(null=True, blank=True)    # "Expected Delivery" — supplier-confirmed
    ack_reference  = models.CharField(max_length=100, blank=True)  # supplier's acknowledgement/sales order number
    notes          = models.TextField(blank=True)
    delivery_address  = models.TextField(blank=True)  # legacy, kept for compatibility
    del_company       = models.CharField(max_length=200, blank=True)
    del_line1         = models.CharField(max_length=200, blank=True)
    del_line2         = models.CharField(max_length=200, blank=True)
    del_city          = models.CharField(max_length=100, blank=True)
    del_county        = models.CharField(max_length=100, blank=True)
    del_postcode      = models.CharField(max_length=20, blank=True)
    del_contact       = models.CharField(max_length=200, blank=True)
    carriage          = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    locked         = models.BooleanField(default=False)
    locked_at      = models.DateTimeField(null=True, blank=True)
    locked_by      = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='pos_locked')
    received       = models.BooleanField(default=False)
    received_at    = models.DateTimeField(null=True, blank=True)
    received_by    = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='pos_received')
    status_before_receive = models.CharField(max_length=20, blank=True)  # for undo
    created_by     = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='pos_created')
    created_at     = models.DateTimeField(auto_now_add=True)
    updated_at     = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.po_number} — {self.supplier.name}"

    def save(self, *args, **kwargs):
        if not self.po_number:
            # PO-0001 style, based on max existing
            last = PurchaseOrder.objects.exclude(po_number='').order_by('-id').first()
            n = 1
            if last and last.po_number.startswith('PO-'):
                try:
                    n = int(last.po_number.split('-')[1]) + 1
                except (ValueError, IndexError):
                    n = PurchaseOrder.objects.count() + 1
            self.po_number = f'PO-{n:04d}'
        super().save(*args, **kwargs)

    @property
    def lines_total(self):
        return sum(line.line_total for line in self.lines.all())

    @property
    def total(self):
        return round(self.lines_total + float(self.carriage), 2)

    @property
    def total_with_vat(self):
        return round(self.total * 1.2, 2)


class PurchaseOrderLine(models.Model):
    LINE_TYPES = [
        ('stock',   'Stock'),
        ('ns',      'Non-Stock'),
        ('message', 'Message'),
    ]
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='lines')
    item_type      = models.CharField(max_length=10, choices=LINE_TYPES, default='stock')
    product        = models.ForeignKey(Product, null=True, blank=True, on_delete=models.SET_NULL)
    description    = models.CharField(max_length=300, blank=True)   # for non-stock / message
    quantity       = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    qty_received   = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    unit_cost      = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    sort_order     = models.PositiveIntegerField(default=0)

    @property
    def qty_outstanding(self):
        return max(float(self.quantity) - float(self.qty_received), 0)

    @property
    def is_fully_received(self):
        if self.item_type == 'message':
            return True
        return float(self.qty_received) >= float(self.quantity)

    class Meta:
        ordering = ['sort_order', 'id']

    @property
    def line_total(self):
        if self.item_type == 'message':
            return 0
        return round(float(self.quantity) * float(self.unit_cost), 2)

    @property
    def display_code(self):
        return self.product.code if self.product else ('' if self.item_type == 'message' else 'NS')

    @property
    def display_desc(self):
        return self.product.description if self.product else self.description


class ProductPriceChange(models.Model):
    product     = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='price_changes')
    old_price   = models.DecimalField(max_digits=10, decimal_places=2)
    new_price   = models.DecimalField(max_digits=10, decimal_places=2)
    supplier    = models.ForeignKey('Supplier', null=True, blank=True, on_delete=models.SET_NULL,
                   help_text='Preferred supplier at the time of this change, if set')
    changed_by  = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    changed_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-changed_at']

    def __str__(self):
        return f"{self.product.code}: £{self.old_price} → £{self.new_price}"


class StockMovement(models.Model):
    MOVEMENT_TYPES = [
        ('received',   'Received (PO)'),
        ('received_undo', 'Receipt Reversed'),
        ('allocated',  'Allocated'),
        ('deallocated','Allocation Released'),
        ('dispatched', 'Dispatched / Sent'),
        ('adjust',     'Manual Adjustment'),
    ]
    product        = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='movements')
    purchase_order = models.ForeignKey(PurchaseOrder, null=True, blank=True, on_delete=models.SET_NULL, related_name='movements')
    project        = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL, related_name='stock_movements')
    movement_type  = models.CharField(max_length=20, choices=MOVEMENT_TYPES, default='adjust')
    qty_change     = models.DecimalField(max_digits=10, decimal_places=2)  # + in, - out
    reason         = models.CharField(max_length=200, blank=True)
    user           = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at     = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def direction(self):
        return 'IN' if float(self.qty_change) >= 0 else 'OUT'

    def __str__(self):
        return f"{self.product.code} {self.qty_change:+} ({self.reason})"


class FittingNote(models.Model):
    title          = models.CharField(max_length=200)
    products       = models.ManyToManyField(Product, related_name='fitting_notes', blank=True)
    templates      = models.ManyToManyField(PickingTemplate, related_name='fitting_notes', blank=True)
    file_data      = StoredBinaryField(null=True, blank=True)
    file_mime      = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    notes          = models.TextField(blank=True)
    uploaded_by    = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['title']

    def __str__(self):
        return self.title

    @property
    def is_pdf(self):
        return (self.file_mime or '').lower() == 'application/pdf' or (self.file_original_name or '').lower().endswith('.pdf')

class QuotePhoto(models.Model):
    """A library photo for quotes, tagged with product codes. When a quote is
    generated, photos whose codes appear in the costing are auto-suggested."""
    title          = models.CharField(max_length=200)
    codes          = models.TextField(blank=True, help_text="Comma or space separated product codes")
    file_data      = StoredBinaryField(null=True, blank=True)
    file_mime      = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    uploaded_by    = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['title']

    def __str__(self):
        return self.title

    def code_list(self):
        import re
        return [c.strip().upper() for c in re.split(r'[,\s]+', self.codes or '') if c.strip()]


class ProjectQuote(models.Model):
    cost           = models.OneToOneField('ProjectCost', on_delete=models.CASCADE, related_name='quote', null=True, blank=True)
    project        = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='quotes', null=True, blank=True)
    photos         = models.ManyToManyField(QuotePhoto, blank=True, related_name='quotes')
    photo_columns  = models.PositiveSmallIntegerField(default=2)
    intro          = models.TextField(blank=True)
    greeting       = models.CharField(max_length=200, blank=True)
    thank_you      = models.TextField(blank=True)
    closing        = models.TextField(blank=True)
    signature_name = models.CharField(max_length=200, blank=True)
    quote_date     = models.CharField(max_length=100, blank=True)
    address_block  = models.TextField(blank=True)
    header_ref     = models.CharField(max_length=300, blank=True)
    supply_line    = models.TextField(blank=True)
    capacity       = models.TextField(blank=True)
    bay_breakdown  = models.TextField(blank=True)
    spec_note      = models.TextField(blank=True)
    main_price     = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    main_price_label = models.CharField(max_length=200, default='Our price to supply, deliver and install:')
    extra_label    = models.CharField(max_length=200, blank=True)
    extra_price    = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    lead_time      = models.CharField(max_length=200, blank=True)
    payment_terms  = models.CharField(max_length=200, blank=True)
    terms_text     = models.TextField(blank=True)
    updated_at     = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Quote — {self.project.project_name}"


class QuoteShareLink(models.Model):
    """A customer-facing, no-login link to view a quote — access is by
    possession of the unguessable token, not by account. Expires 30 days
    after creation, and goes stale (view-only, no Accept) if the quote
    is edited after the link was generated."""
    quote               = models.ForeignKey(ProjectQuote, on_delete=models.CASCADE, related_name='share_links')
    token               = models.CharField(max_length=64, unique=True, db_index=True)
    quote_updated_snapshot = models.DateTimeField(help_text='quote.updated_at at the moment this link was generated')
    is_retired          = models.BooleanField(default=False, help_text='Superseded by a newer link generated for the same quote')
    created_at          = models.DateTimeField(auto_now_add=True)
    created_by          = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)

    EXPIRY_DAYS = 30

    @property
    def expires_at(self):
        from datetime import timedelta
        return self.created_at + timedelta(days=self.EXPIRY_DAYS)

    @property
    def is_expired(self):
        from django.utils import timezone
        return timezone.now() > self.expires_at

    @property
    def is_stale(self):
        """True if the quote has been edited since this link was generated."""
        return self.quote.updated_at > self.quote_updated_snapshot

    def __str__(self):
        return f"Share link for {self.quote}"


class ProformaInvoice(models.Model):
    cost           = models.OneToOneField('ProjectCost', on_delete=models.CASCADE, related_name='proforma', null=True, blank=True)
    project        = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='proformas', null=True, blank=True)
    order_no       = models.CharField(max_length=100, blank=True)
    invoice_date   = models.CharField(max_length=100, blank=True)
    invoice_to     = models.TextField(blank=True)
    delivery_to    = models.CharField(max_length=300, blank=True, default='AS INVOICE')
    ezr_contact    = models.CharField(max_length=200, blank=True)
    po_number      = models.CharField(max_length=100, blank=True)
    requisitioner  = models.CharField(max_length=100, blank=True)
    shipped_via    = models.CharField(max_length=100, blank=True)
    fob_point      = models.CharField(max_length=100, blank=True)
    terms          = models.CharField(max_length=100, blank=True, default='PRO-FORMA')
    comments       = models.TextField(blank=True)
    description    = models.TextField(blank=True)
    goods_total    = models.DecimalField(max_digits=12, decimal_places=2, default=0)   # ex-VAT order value
    deposit_pct    = models.PositiveSmallIntegerField(default=50)
    vat_rate       = models.DecimalField(max_digits=5, decimal_places=2, default=20)
    shipping       = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    updated_at     = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Pro-Forma — {self.project.project_name}"


class PriceListItem(models.Model):
    """Editable price list for Trimline and Longspan items. Costings read from here."""
    CATEGORY_CHOICES = [
        ('ls_frame', 'Longspan Frame'),
        ('ls_shelf', 'Longspan Shelf Level'),
        ('ls_trolley', 'Longspan Trolley'),
        ('trimline', 'Trimline'),
        ('other', 'Other'),
    ]
    product_line = models.CharField(max_length=10, default='longspan')
    category     = models.CharField(max_length=60, choices=CATEGORY_CHOICES, default='ls_frame')
    code         = models.CharField(max_length=60, blank=True)   # e.g. size key '3000x900'
    label        = models.CharField(max_length=200)
    price        = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    weight       = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    sort_order   = models.PositiveIntegerField(default=0)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['product_line', 'category', 'sort_order', 'label']

    def __str__(self):
        return f"{self.label} — £{self.price}"

class QuoteAttachedPhoto(models.Model):
    """A photo manually uploaded to a specific quote, with size and order."""
    SIZE_CHOICES = [('small','Small'),('medium','Medium'),('large','Large')]
    quote        = models.ForeignKey(ProjectQuote, on_delete=models.CASCADE, related_name='attached_photos')
    file_data    = StoredBinaryField(null=True, blank=True)
    file_mime    = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    size         = models.CharField(max_length=10, choices=SIZE_CHOICES, default='medium')
    sort_order   = models.PositiveIntegerField(default=0)
    uploaded_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'pk']

class ProjectPresence(models.Model):
    project   = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='presences')
    user      = models.ForeignKey(User, on_delete=models.CASCADE)
    last_seen = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('project', 'user')

    def __str__(self):
        return f"{self.user} in {self.project}"


class DeliveryPhase(models.Model):
    """A delivery phase/drop for a project (e.g. Phase 1: ground floor)."""
    project      = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='delivery_phases')
    label        = models.CharField(max_length=200)              # e.g. "Phase 1 — Ground floor"
    delivered_on = models.DateField(null=True, blank=True)
    delivered    = models.BooleanField(default=False)
    notes        = models.TextField(blank=True)
    sort_order   = models.PositiveIntegerField(default=0)
    created_at   = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'id']

    def __str__(self):
        return f"{self.project.project_name} — {self.label}"


class Feedback(models.Model):
    KINDS = [('idea', 'Idea'), ('problem', 'Problem'), ('question', 'Question')]
    STATUSES = [('new', 'New'), ('planned', 'Planned'), ('done', 'Done'), ('declined', 'Not doing')]
    user       = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='feedback')
    kind       = models.CharField(max_length=10, choices=KINDS, default='idea')
    message    = models.TextField()
    page       = models.CharField(max_length=300, blank=True)
    status     = models.CharField(max_length=10, choices=STATUSES, default='new')
    reply      = models.TextField(blank=True, help_text='Short answer or update shown to the person who sent it')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_kind_display()}: {self.message[:40]}"


class FitterLink(models.Model):
    """Private no-login link for an (outsourced) fitter to report on one job from a phone.
    Valid until the project is Completed/Cancelled or the link is revoked."""
    project    = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='fitter_links')
    token      = models.CharField(max_length=64, unique=True, db_index=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='fitter_links')
    is_revoked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_active(self):
        return (not self.is_revoked) and not self.project.deleted_at and self.project.status not in ('completed', 'cancelled')

    def __str__(self):
        return f"Fitter link — {self.project}"


class FitterSubmission(models.Model):
    link          = models.ForeignKey(FitterLink, on_delete=models.CASCADE, related_name='submissions')
    project       = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='fitter_submissions')
    fitter_name   = models.CharField(max_length=200)
    work_completed = models.BooleanField(default=False)
    site_clear    = models.BooleanField(default=False)
    return_visit  = models.BooleanField(default=False)
    snags         = models.TextField(blank=True)
    customer_name = models.CharField(max_length=200, blank=True)
    signed        = models.BooleanField(default=False)
    no_signature_reason = models.CharField(max_length=300, blank=True)
    photo_count   = models.PositiveIntegerField(default=0)
    document      = models.ForeignKey('ProjectDocument', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    submitted_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-submitted_at']


class ProjectFittingFile(models.Model):
    """A drawing/file added to ONE job's Fitting Notes page (not part of the shared library)."""
    project   = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='fitting_files')
    title     = models.CharField(max_length=200)
    file_data = StoredBinaryField(null=True, blank=True)
    file_mime = models.CharField(max_length=100, blank=True)
    file_original_name = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['uploaded_at']

    @property
    def is_pdf(self):
        return (self.file_mime or '').lower() == 'application/pdf' or (self.file_original_name or '').lower().endswith('.pdf')


class ProjectHiddenFittingNote(models.Model):
    """A library fitting note switched off for one job (it stays in the library for other jobs)."""
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='hidden_fitting_notes')
    note    = models.ForeignKey('FittingNote', on_delete=models.CASCADE, related_name='hidden_on')

    class Meta:
        unique_together = [['project', 'note']]


class PinnedProject(models.Model):
    """A project a user has starred so it shows in their own 'pinned' list."""
    user    = models.ForeignKey(User, on_delete=models.CASCADE, related_name='pinned_projects')
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='pins')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'project')
        ordering = ['-created_at']


class CalendarEvent(models.Model):
    """A meeting, site visit, Zoom call etc. put on the calendar by a user.
    Private events are only shown to their creator; 'everyone' events show on every user's calendar."""
    KIND_CHOICES = [
        ('meeting',    'Meeting'),
        ('site_visit', 'Site visit'),
        ('zoom',       'Zoom meeting'),
        ('other',      'Other'),
    ]
    VISIBILITY_CHOICES = [
        ('private',  'Private (only me)'),
        ('everyone', 'Visible to everyone'),
    ]
    title      = models.CharField(max_length=200)
    kind       = models.CharField(max_length=12, choices=KIND_CHOICES, default='meeting')
    date       = models.DateField(db_index=True)
    all_day    = models.BooleanField(default=False)
    start_time = models.TimeField(null=True, blank=True)
    end_time   = models.TimeField(null=True, blank=True)
    location   = models.CharField(max_length=300, blank=True, help_text='Place, address or meeting link')
    notes      = models.TextField(blank=True)
    visibility = models.CharField(max_length=10, choices=VISIBILITY_CHOICES, default='private')
    REMIND_CHOICES = [
        ('',      'No reminder'),
        ('0',     'At the start time'),
        ('15',    '15 minutes before'),
        ('60',    '1 hour before'),
        ('1440',  '1 day before'),
        ('morning', 'Morning of the day (8:00)'),
    ]
    remind = models.CharField(max_length=8, blank=True, default='', choices=REMIND_CHOICES)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='calendar_events')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', '-all_day', 'start_time', 'id']

    def __str__(self):
        return f'{self.title} ({self.date})'

    @property
    def time_text(self):
        if self.all_day or not self.start_time:
            return 'All day'
        t = self.start_time.strftime('%H:%M')
        return f'{t}–{self.end_time.strftime("%H:%M")}' if self.end_time else t



# ── CRM: stakeholders (architects, contractors, ...) linked to projects through a role ──────────

class ContactRole(models.Model):
    """A role someone can have on a project (Architect, Main contractor, ...). Editable by superusers."""
    name       = models.CharField(max_length=80, unique=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class CrmOrganisation(models.Model):
    TYPES = [('customer', 'Customer'), ('architect', 'Architect'), ('contractor', 'Contractor'),
             ('consultant', 'Consultant'), ('supplier', 'Supplier'), ('other', 'Other')]
    name     = models.CharField(max_length=200)
    org_type = models.CharField(max_length=20, choices=TYPES, default='other')
    phone    = models.CharField(max_length=40, blank=True)
    email    = models.EmailField(blank=True)
    town     = models.CharField(max_length=100, blank=True)
    notes    = models.TextField(blank=True)
    customer_profile = models.ForeignKey('CustomerProfile', null=True, blank=True, on_delete=models.SET_NULL, related_name='crm_orgs',
                                         help_text='Set when this organisation is one of your existing customers')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class CrmPerson(models.Model):
    organisation = models.ForeignKey(CrmOrganisation, null=True, blank=True, on_delete=models.SET_NULL, related_name='people')
    name      = models.CharField(max_length=200)
    job_title = models.CharField(max_length=100, blank=True)
    phone     = models.CharField(max_length=40, blank=True)
    email     = models.EmailField(blank=True)
    notes     = models.TextField(blank=True)
    usual_role = models.ForeignKey('ContactRole', null=True, blank=True, on_delete=models.SET_NULL, related_name='usual_for',
                                   help_text='Pre-filled when this person is added to a new project')
    customer_contact = models.OneToOneField('CustomerContact', null=True, blank=True, on_delete=models.SET_NULL, related_name='crm_person',
                                            help_text='Set when this person came from an existing customer contact')
    # Suggested from a dragged-in email: waits in the "To confirm" list until the user confirms it
    pending         = models.BooleanField(default=False)
    pending_company = models.CharField(max_length=200, blank=True)
    pending_guess   = models.BooleanField(default=False, help_text='The company was guessed from the email ending')
    source_note     = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ProjectPerson(models.Model):
    """'This person is the <role> on this project.'"""
    project = models.ForeignKey('Project', on_delete=models.CASCADE, related_name='people_links')
    person  = models.ForeignKey(CrmPerson, on_delete=models.CASCADE, related_name='project_links')
    role    = models.ForeignKey(ContactRole, null=True, blank=True, on_delete=models.SET_NULL, related_name='links')
    note    = models.CharField(max_length=300, blank=True)
    added_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        unique_together = [('project', 'person', 'role')]


class CrmNote(models.Model):
    """A dated note / call log on a person or a company, optionally with a follow-up reminder."""
    KINDS = [('note', 'Note'), ('call', 'Call'), ('email', 'Email'), ('meeting', 'Meeting'), ('quote', 'Quote')]
    person       = models.ForeignKey(CrmPerson, null=True, blank=True, on_delete=models.CASCADE, related_name='history')
    organisation = models.ForeignKey(CrmOrganisation, null=True, blank=True, on_delete=models.CASCADE, related_name='history')
    kind       = models.CharField(max_length=10, choices=KINDS, default='note')
    text       = models.TextField()
    follow_up  = models.DateField(null=True, blank=True)
    reminder   = models.ForeignKey('Reminder', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class ProjectEmail(models.Model):
    """An email dragged onto a project (superusers only for now). One row per conversation: a newer copy of the
    same thread replaces the stored text and keeps the older attachments."""
    project    = models.ForeignKey('Project', on_delete=models.CASCADE, related_name='emails')
    subject    = models.CharField(max_length=300, blank=True)
    sender     = models.CharField(max_length=300, blank=True)
    to_text    = models.TextField(blank=True)
    cc_text    = models.TextField(blank=True)
    sent_at    = models.DateTimeField(null=True, blank=True)
    date_text  = models.CharField(max_length=60, blank=True)
    body       = models.TextField(blank=True)
    message_id = models.CharField(max_length=300, blank=True, db_index=True)
    refs       = models.TextField(blank=True, help_text='Message-IDs of the earlier emails in this thread (space separated)')
    attachments_note = models.CharField(max_length=200, blank=True)
    # the stored email file itself, shown in the project's Documents (its attachments are ProjectDocument.from_email)
    document   = models.ForeignKey('ProjectDocument', null=True, blank=True, on_delete=models.SET_NULL, related_name='email_records')
    update_of  = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='possible_updates',
                                   help_text='Set when this looks like a newer copy of another email and needs a decision')
    added_by   = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    added_at   = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-added_at']

    def __str__(self):
        return f"{self.subject} — {self.project}"


class ProjectEmailAttachment(models.Model):
    email     = models.ForeignKey(ProjectEmail, on_delete=models.CASCADE, related_name='attachments')
    filename  = models.CharField(max_length=255)
    mime      = models.CharField(max_length=100, blank=True)
    size      = models.PositiveIntegerField(default=0)
    file_data = StoredBinaryField(null=True, blank=True)

    class Meta:
        ordering = ['filename']


class DuplicateDismissal(models.Model):
    """A pair the user said is NOT a duplicate, so the Tidy up page stops suggesting it."""
    KINDS = [('customer', 'Customer'), ('person', 'Contact')]
    kind  = models.CharField(max_length=10, choices=KINDS)
    low_id  = models.PositiveIntegerField()
    high_id = models.PositiveIntegerField()
    dismissed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [('kind', 'low_id', 'high_id')]
