from django.db.models.signals import pre_delete
from django.dispatch import receiver

from donations.models.donors import Donor
from donations.models.ngos import Ngo
from donations.workers.anonymize_donors import schedule_donors_anonymization


@receiver(pre_delete, sender=Ngo)
def anonymize_deleted_ngo_donors(sender: type[Ngo], instance: Ngo, **kwargs) -> None:
    schedule_donors_anonymization(Donor.objects.filter(ngo=instance))
