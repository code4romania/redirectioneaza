import logging

from django.conf import settings
from django.db.models import QuerySet
from django.utils import timezone

from donations.models.donors import Donor
from redirectioneaza.common.async_wrapper import async_wrapper

logger = logging.getLogger(__name__)


def anonymize_donor(donor_id: int) -> None:
    donor: Donor | None = Donor.objects.filter(pk=donor_id).first()
    if not donor:
        logger.warning("Donor %s no longer exists and cannot be anonymized", donor_id)
        return

    donor.remove_personal_data()


def schedule_donor_anonymization(donor_id: int) -> None:
    Donor.objects.filter(pk=donor_id, personal_data_removal_started_at__isnull=True).update(
        personal_data_removal_started_at=timezone.now()
    )

    async_wrapper(anonymize_donor, async_flag=settings.USER_ANONYMIZATION_METHOD, donor_id=donor_id)


def schedule_donors_anonymization(donors: QuerySet[Donor]) -> None:
    donor_ids: list[int] = list(
        donors.filter(personal_data_removal_started_at__isnull=True).values_list("pk", flat=True)
    )

    for donor_id in donor_ids:
        schedule_donor_anonymization(donor_id)
