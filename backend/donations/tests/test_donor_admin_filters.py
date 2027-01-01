from django.contrib import admin
from django.test import TestCase
from django.utils import timezone

from donations.admin.donors import DonorAdmin, HasPersonalDataFilter
from donations.models.donors import Donor


class DonorPersonalDataFilterTests(TestCase):
    def setUp(self):
        self.donor = Donor.objects.create(email="donor@example.com")
        self.anonymized_donor = Donor.objects.create(personal_data_removed_at=timezone.now())

    def _get_filtered_donors(self, value: str) -> list[Donor]:
        params = {"has_personal_data": [value]}
        personal_data_filter = HasPersonalDataFilter(None, params, Donor, DonorAdmin(Donor, admin.site))

        return list(personal_data_filter.queryset(None, Donor.objects.all()))

    def test_donors_with_personal_data(self):
        self.assertEqual(self._get_filtered_donors("yes"), [self.donor])

    def test_donors_without_personal_data(self):
        self.assertEqual(self._get_filtered_donors("no"), [self.anonymized_donor])
