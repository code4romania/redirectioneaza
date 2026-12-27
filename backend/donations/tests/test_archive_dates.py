from datetime import date, datetime, timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from donations.models.common import JobStatusChoices
from donations.models.donors import Donor
from donations.models.jobs import Job
from donations.models.ngos import Cause, Ngo
from donations.views.download_donations import main as archives
from redirectioneaza.common.testing.client import ApexClient
from users.models import User


@override_settings(UNLIMITED_CURRENT_YEAR_REDIRECTIONS_DOWNLOAD=True, FORMS_DOWNLOAD_METHOD="async")
class ArchiveDateTests(TestCase):
    """Exercise the same date range from the archive request through to packaging."""

    def setUp(self) -> None:
        """Use an organization with one cause and a local test client."""
        self.ngo: Ngo = Ngo.objects.create(name="Example", registration_number="123", has_online_tax_account=True)
        self.cause: Cause = Cause.objects.create(
            ngo=self.ngo,
            name="Example cause",
            description="Sample",
            slug="example",
            is_main=True,
            allow_online_collection=True,
            bank_account="sample",
        )
        self.user: User = User.objects.create_user(ngo=self.ngo)
        self.client: ApexClient = ApexClient()
        self.client.force_login(self.user)
        self.year: int = timezone.now().year
        self.first: date = date(self.year, 3, 3)
        self.last: date = date(self.year, 4, 12)
        self.url: str = reverse("api-generate-cause-archive")

    def _submit(self, **dates: str) -> Job:
        with patch("donations.views.api.call_command") as enqueue:
            response: HttpResponse = self.client.post(self.url, {"cause_slug": self.cause.slug, **dates})
            self.assertRedirects(response, reverse("my-organization:archives"), fetch_redirect_response=False)
            job: Job = Job.objects.get()
            enqueue.assert_called_once_with("download_donations", job.pk)
            return job

    def _donate(self, timestamp: datetime, *, signed: bool = True, available: bool = True) -> Donor:
        donor: Donor = Donor.objects.create(
            ngo=self.ngo, cause=self.cause, has_signed=signed, is_available=available, county="Cluj"
        )
        Donor.objects.filter(pk=donor.pk).update(date_created=timestamp)
        return donor

    def _packaged_ids(self, job: Job) -> list[int]:
        with (
            TemporaryDirectory() as directory,
            self.settings(MEDIA_ROOT=directory),
            patch.object(archives, "send_email"),
            patch.object(archives, "_get_pdf_url", return_value="sample"),
            patch.object(archives, "_download_file", return_value=b"sample"),
            patch.object(archives, "add_xml_to_zip", wraps=archives.add_xml_to_zip) as add_xml,
        ):
            archives.download_donations_job(job.pk)
            job.refresh_from_db()
            self.assertEqual(job.status, JobStatusChoices.DONE)
            xml_ids: list[int] = [donor.pk for call in add_xml.call_args_list for donor in call.args[1]]
            self.assertEqual(job.number_of_donations, len(xml_ids))
            with job.zip.open() as stream, ZipFile(stream) as archive:
                documents: list[str] = [name for name in archive.namelist() if name.startswith("pdf/")]
                self.assertIn("index.csv", archive.namelist())
                self.assertEqual(
                    len([name for name in archive.namelist() if name.endswith(".xml")]), add_xml.call_count
                )
                self.assertEqual(len(documents), len(xml_ids))
                for donor_id in xml_ids:
                    self.assertTrue(any(name.endswith(f"__d{donor_id:06d}.pdf") for name in documents))
            return xml_ids

    def test_includes_local_calendar_days_and_only_eligible_forms(self) -> None:
        """Both local midnights count, including across a daylight saving change."""
        start: datetime = timezone.make_aware(datetime.combine(self.first, datetime.min.time()))
        after: datetime = timezone.make_aware(datetime.combine(self.last + timedelta(days=1), datetime.min.time()))
        self._donate(start - timedelta(microseconds=1))
        first: Donor = self._donate(start)
        last: Donor = self._donate(after - timedelta(microseconds=1))
        self._donate(after)
        self._donate(start, signed=False)
        self._donate(start, available=False)
        job: Job = self._submit(forms_from=self.first.isoformat(), forms_to=self.last.isoformat())
        self.assertEqual(self._packaged_ids(job), [last.pk, first.pk])

    def test_no_dates_keeps_full_year(self) -> None:
        """Existing archive requests still include the entire current year."""
        self._donate(timezone.make_aware(datetime(self.year - 1, 12, 31)))
        first: Donor = self._donate(timezone.make_aware(datetime(self.year, 1, 1)))
        last: Donor = self._donate(timezone.make_aware(datetime(self.year, 12, 31)))
        self.assertEqual(self._packaged_ids(self._submit()), [last.pk, first.pk])

    @override_settings(DONATIONS_XML_LIMIT_PER_FILE=1)
    def test_county_batches_respect_start_date(self) -> None:
        """County batches must use the same records as the ZIP contents."""
        self._donate(timezone.make_aware(datetime(self.year, 3, 2)))
        first: Donor = self._donate(timezone.make_aware(datetime(self.year, 3, 3)))
        second: Donor = self._donate(timezone.make_aware(datetime(self.year, 3, 4)))
        job: Job = self._submit(forms_from=self.first.isoformat())
        self.assertEqual(job.forms_to, date(self.year, 12, 31))
        self.assertCountEqual(self._packaged_ids(job), [first.pk, second.pk])

    def test_empty_period_does_not_send_an_archive(self) -> None:
        """An end date before the first form must not fall back to all records."""
        self._donate(timezone.make_aware(datetime(self.year, 4, 13)))
        job: Job = self._submit(forms_to=self.last.isoformat())
        self.assertEqual(job.forms_from, date(self.year, 1, 1))
        with patch.object(archives, "send_email") as notify:
            archives.download_donations_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.number_of_donations, 0)
        self.assertEqual(job.status, JobStatusChoices.ERROR)
        notify.assert_not_called()

    def test_date_controls_and_archive_history(self) -> None:
        """Both dates are selectable and identify the archive after submission."""
        self._donate(timezone.make_aware(datetime(self.year, 3, 4)))
        page: HttpResponse = self.client.get(reverse("my-organization:redirections"))
        self.assertContains(page, 'name="forms_from"')
        self.assertContains(page, 'name="forms_to"')
        self.assertContains(page, f'min="{self.year}-01-01"')
        self.assertContains(page, f'max="{self.year}-12-31"')
        self._submit(forms_from=self.first.isoformat(), forms_to=self.last.isoformat())
        history: HttpResponse = self.client.get(reverse("my-organization:archives"))
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.context["archive_jobs"][0]["forms_from"], self.first)
        self.assertEqual(history.context["archive_jobs"][0]["forms_to"], self.last)

    def test_single_day(self) -> None:
        """The same date can be used for both endpoints."""
        first: Donor = self._donate(timezone.make_aware(datetime(self.year, 3, 3, 12)))
        self._donate(timezone.make_aware(datetime(self.year, 3, 4)))
        job: Job = self._submit(forms_from=self.first.isoformat(), forms_to=self.first.isoformat())
        self.assertEqual(self._packaged_ids(job), [first.pk])

    def test_rejects_invalid_period_before_queueing(self) -> None:
        """A bad date must never fall back to exporting all the forms."""
        with patch("donations.views.api.call_command") as enqueue:
            for start, end in (
                ("not-a-date", ""),
                ("", f"{self.year}-02-31"),
                (self.last.isoformat(), self.first.isoformat()),
                (f"{self.year - 1}-12-31", ""),
                ("", f"{self.year + 1}-01-01"),
            ):
                with self.subTest(start=start, end=end):
                    response: HttpResponse = self.client.post(
                        self.url, {"cause_slug": self.cause.slug, "forms_from": start, "forms_to": end}
                    )
                    self.assertRedirects(
                        response, reverse("my-organization:redirections"), fetch_redirect_response=False
                    )
                    self.assertFalse(Job.objects.exists())
            enqueue.assert_not_called()
