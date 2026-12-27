from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('donations', '0050_drop_psql_text_search'),
    ]

    operations = [
        migrations.AddField(
            model_name='job',
            name='forms_from',
            field=models.DateField(blank=True, null=True, verbose_name='Forms received from'),
        ),
        migrations.AddField(
            model_name='job',
            name='forms_to',
            field=models.DateField(blank=True, null=True, verbose_name='Forms received through'),
        ),
    ]
