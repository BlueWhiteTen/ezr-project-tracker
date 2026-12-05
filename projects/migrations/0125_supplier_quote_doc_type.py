from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('projects', '0124_event_reminders'),
    ]

    operations = [
        migrations.AlterField(
            model_name='projectdocument',
            name='doc_type',
            field=models.CharField(
                choices=[
                    ('drawing', 'Drawing'),
                    ('quote', 'Quote'),
                    ('supplier_quote', "Supplier's quote"),
                    ('contract', 'Contract'),
                    ('risk_assessment', 'Risk Assessment'),
                    ('method_statement', 'Method Statement'),
                    ('rams', 'RAMS (old, combined)'),
                    ('survey', 'Survey'),
                    ('photo', 'Photo'),
                    ('other', 'Other'),
                ],
                default='other',
                max_length=20,
            ),
        ),
    ]
