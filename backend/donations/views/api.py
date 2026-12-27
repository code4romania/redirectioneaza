import logging
from datetime import date
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import SuspiciousOperation
from django.core.files import File
from django.core.management import call_command
from django.db import DatabaseError
from django.http import Http404, HttpRequest, HttpResponseRedirect, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView

from ..forms.ngo_account import ArchiveDatesForm
from ..models.common import JobStatusChoices
from ..models.jobs import Job
from ..models.ngos import NGO_CAUSES_QUERY_CACHE_KEY, Cause, CauseVisibilityChoices, Ngo
from ..pdf import create_cause_pdf
from ..workers.update_organization import update_organization
from .base import BaseTemplateView
from .common.misc import (
    get_cause_response_item,
    has_archive_generation_deadline_passed,
    has_recent_archive_job,
)
from .common.search import CauseSearchMixin

logger = logging.getLogger(__name__)

UserModel = get_user_model()


class UpdateFromNgohub(BaseTemplateView):
    def post(self, request, *args, **kwargs):
        redirect_success = redirect(reverse("my-organization:dashboard"))
        redirect_error = redirect(reverse("home"))

        user = request.user

        if not user.ngo or not user.ngo.is_active:
            return redirect_error

        update_organization(user.ngo.pk)

        return redirect_success


class SearchCausesApi(TemplateView, CauseSearchMixin):
    queryset = Cause.public_active

    def get(self, request, *args, **kwargs):
        causes = self.search()

        response: list[dict] = []
        for cause in causes:
            if not cause.slug:
                continue

            response.append(get_cause_response_item(cause))

        return JsonResponse(response, safe=False)


class GetCausePrefilledForm(TemplateView):
    def get(self, request, cause_slug, *args, **kwargs):
        try:
            cause = Cause.objects.get(slug=cause_slug)
        except Cause.DoesNotExist:
            raise Http404

        # if we have a form created for this ngo, return the url
        if cause.prefilled_form:
            return redirect(cause.prefilled_form.url)

        pdf = create_cause_pdf(cause, cause.ngo)

        # filename = "Formular 2% - {0}.pdf".format(ngo.name)
        filename = "formular_donatie.pdf"
        try:
            cause.prefilled_form.save(filename, File(pdf))
            logger.info(f"Prefilled form saved successfully: {filename}")
        except OSError as file_error:
            logger.error(f"File handling error while saving {filename}: {file_error}")
        except DatabaseError as db_error:
            logger.error(f"Database error while saving prefilled form {filename}: {db_error}")
        except SuspiciousOperation as sus_error:
            logger.warning(f"Suspicious operation detected when saving {filename}: {sus_error}")
        except AttributeError:
            # if the form file didn't reach the storage yet, redirect the user back to the download page
            logger.exception(f"{filename}")
        except Exception:
            logger.exception(f"Unexpected error while saving prefilled form {filename}")
        finally:
            # close the file after it has been uploaded
            pdf.close()

        if not cause.prefilled_form:
            logger.error(f"Prefilled form was not created for cause {cause_slug}.")
            messages.error(request, _("An error occurred while generating the prefilled form."))
            if settings.ENABLE_MULTIPLE_FORMS:
                return redirect(reverse_lazy("my-organization:causes"))
            else:
                return redirect(reverse_lazy("my-organization:presentation"))

        return redirect(cause.prefilled_form.url)


class GenerateCauseArchive(BaseTemplateView):
    """Queue an ANAF archive for one of the organization's causes."""

    def generate_archive_for_cause_slug(
        self,
        cause_slug: str | None,
        request: HttpRequest,
        *,
        forms_from: date | None = None,
        forms_to: date | None = None,
    ) -> Job | None:
        """Keep the selected dates on the job so retries use the same bounds."""
        if not cause_slug:
            return None

        ngo: Ngo = request.user.ngo
        if not ngo or not ngo.can_receive_redirections:
            return None

        try:
            cause = ngo.causes.get(slug=cause_slug)
        except Cause.DoesNotExist:
            return None

        if has_recent_archive_job(cause):
            return None

        if has_archive_generation_deadline_passed():
            return None

        new_job: Job = Job(ngo=ngo, cause=cause, owner=request.user, forms_from=forms_from, forms_to=forms_to)
        new_job.save()

        try:
            if settings.FORMS_DOWNLOAD_METHOD == "async":
                call_command("download_donations", new_job.pk)
            else:
                call_command("download_donations", new_job.pk, "--run")
        except Exception as e:  # noqa: BLE001  # we want to log all exception types
            logger.error(e)

            new_job.status = JobStatusChoices.ERROR
            new_job.save()

        # noinspection StrFormat
        cache.delete(NGO_CAUSES_QUERY_CACHE_KEY.format(ngo=ngo))
        return new_job

    @method_decorator(login_required(login_url=reverse_lazy("login")))
    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseRedirect:
        """Validate the dates before starting the archive job."""
        success_redirect_url: str = reverse("my-organization:archives")
        failure_response: HttpResponseRedirect = redirect("my-organization:redirections")
        cause_slug: str | None = request.POST.get("cause_slug")

        dates: ArchiveDatesForm = ArchiveDatesForm(request.POST)
        if not dates.is_valid():
            for errors in dates.errors.values():
                messages.error(request, errors[0])
            return failure_response

        status: Job | None = self.generate_archive_for_cause_slug(
            cause_slug, request, forms_from=dates.cleaned_data["forms_from"], forms_to=dates.cleaned_data["forms_to"]
        )
        if not status:
            messages.error(request, _("No archives were generated"))
            return failure_response

        return redirect(success_redirect_url)


class ChangeCauseVisibility(BaseTemplateView):
    @method_decorator(login_required(login_url=reverse_lazy("login")))
    def post(self, request, *args, **kwargs):
        response_url = redirect(reverse("my-organization:causes"))

        post_data = request.POST
        cause_slug: str = post_data.get("cause_slug")
        visibility: str = post_data.get("visibility")

        ngo: Ngo = request.user.ngo
        if not ngo or not ngo.can_receive_redirections:
            messages.error(request, _("Your organization can not receive forms currently."))
            return redirect(reverse("my-organization:presentation"))

        try:
            cause = ngo.causes.get(slug=cause_slug)
        except Cause.DoesNotExist:
            messages.error(request, _("The cause you are trying to edit does not exist."))
            return response_url

        if visibility not in CauseVisibilityChoices.values:
            messages.error(request, _("The visibility value is not valid."))
            return response_url

        cause.visibility = visibility
        cause.save()

        messages.success(
            request, _("The visibility of '%(cause_name)s' has been updated successfully.") % {"cause_name": cause.name}
        )

        # noinspection StrFormat
        cache.delete(NGO_CAUSES_QUERY_CACHE_KEY.format(ngo=ngo))

        return response_url
