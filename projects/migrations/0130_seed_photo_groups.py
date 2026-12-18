from django.db import migrations

GROUPS = [
    ('type', 'Type', True),
    ('colour', 'Upright colour', False),
    ('decking', 'Decking material', False),
    ('operation', 'Operation', False),
    ('application', 'Application', False),
]


def seed(apps, schema_editor):
    PhotoGroup = apps.get_model('projects', 'PhotoGroup')
    for i, (key, label, is_type) in enumerate(GROUPS):
        PhotoGroup.objects.get_or_create(key=key, defaults={'label': label, 'sort_order': i, 'is_type': is_type})


class Migration(migrations.Migration):
    dependencies = [('projects', '0129_photo_groups')]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
