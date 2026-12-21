import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('activity_pub', '0118_impact_measurement'),
    ]

    operations = [
        migrations.RenameModel(
            old_name='Observation',
            new_name='Valuation',
        ),
        migrations.RenameField(
            model_name='valuation',
            old_name='measured_property',
            new_name='about',
        ),
        migrations.AlterModelOptions(
            name='valuation',
            options={'verbose_name': 'valuation', 'verbose_name_plural': 'valuations'},
        ),
        migrations.AlterField(
            model_name='valuation',
            name='about',
            field=models.URLField(
                help_text='IRI of what is valued, e.g. an SDG: http://metadata.un.org/sdg/13',
                verbose_name='about',
            ),
        ),
        migrations.AlterField(
            model_name='valuation',
            name='impact_measurement',
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='valuations',
                to='activity_pub.impactmeasurement',
                verbose_name='impact measurement',
            ),
        ),
    ]
