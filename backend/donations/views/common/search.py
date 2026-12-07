from typing import Any

from django.conf import settings
from django.db.models import Case, IntegerField, Q, QuerySet, Value, When
from django.utils.translation import gettext_lazy as _
from django.views.generic import ListView
from rapidfuzz import fuzz, process, utils

from donations.models.donors import Donor
from donations.models.ngos import Cause
from utils.text.registration_number import probable_registration_number


class CommonSearchMixin(ListView):
    def get_search_results(self, queryset: QuerySet, query: str, language_code: str) -> QuerySet:
        raise NotImplementedError("You must add your own logic for searching")

    def _search_query(self) -> str:
        search_string = self.request.GET.get("q", "").strip()[:100]

        if len(search_string) < 3:
            return ""

        return search_string

    def _search_placeholder(self) -> str:
        search_string = self.request.GET.get("q", "").strip()

        if 0 < len(search_string) < 3:
            return _("The search query must be at least 3 characters long")

        return ""

    def search(self, queryset: QuerySet[Any] | None = None) -> QuerySet:
        query = self._search_query()

        if not queryset:
            if not self.queryset:
                return queryset.none()  # TODO: this looks weird
            queryset = self.queryset

        if not query or len(query) < settings.SEARCH_QUERY_MIN_LENGTH:
            return queryset.all()

        language_code: str = settings.LANGUAGE_CODE
        if hasattr(self.request, "LANGUAGE_CODE") and self.request.LANGUAGE_CODE:
            language_code = self.request.LANGUAGE_CODE
        language_code = language_code.lower()

        try:
            return self.get_search_results(queryset, query, language_code)
        except ValueError:
            return queryset.none()


class CauseSearchMixin(CommonSearchMixin):
    @classmethod
    def get_search_results(cls, queryset: QuerySet, query: str, language_code: str) -> QuerySet[Cause]:
        query_filter = Q(name__icontains=query)

        # If the query looks like a registration number then also try to find the main causes owned by
        # organisations which have that registration number
        registration_number = probable_registration_number(query)
        if registration_number:
            query_filter = query_filter | (Q(ngo__registration_number=registration_number) & Q(is_main=True))

        exact_causes: QuerySet[Cause] = queryset.filter(query_filter).annotate(
            source_rank=Value(0, output_field=IntegerField()),
            fuzzy_rank=Value(0, output_field=IntegerField()),
        )

        if not settings.ENABLE_FUZZY_SEARCH:
            return exact_causes

        cause_names = dict(queryset.values_list("id", "name"))

        fuzzy_names = process.extract(
            query, cause_names, scorer=fuzz.partial_ratio, score_cutoff=50, limit=10, processor=utils.default_process
        )
        print(fuzzy_names)

        matched_ids = [fuzzy_name[2] for fuzzy_name in fuzzy_names]

        # We must preserve the order so that the best fuzzy match comes first
        preserved_order = Case(
            *[When(id=pk, then=pos) for pos, pk in enumerate(matched_ids)],
            default=len(matched_ids),
            output_field=IntegerField(),
        )

        fuzzy_causes = (queryset.filter(id__in=matched_ids)).annotate(
            source_rank=Value(1, output_field=IntegerField()),
            fuzzy_rank=preserved_order,
        )

        # Fuzzy matches are added after the exact matches
        return exact_causes.union(fuzzy_causes).order_by("source_rank", "fuzzy_rank")

        # # 1. Exact match IDs
        # exact_ids = set(exact_qs.values_list("id", flat=True))

        # # 2. Deduplicated fuzzy match IDs in RapidFuzz order
        # fuzzy_ids = [
        #     fuzzy_name[2]
        #     for fuzzy_name in fuzzy_names
        #     if fuzzy_name[2] not in exact_ids
        # ]

        # all_ids = exact_ids | set(fuzzy_ids)
        # if not all_ids:
        #     return queryset.none()

        # # 3. Build ranking: 0 for exact matches, 1..N for fuzzy matches
        # ordering_cases = [When(id__in=exact_ids, then=0)] + [
        #     When(id=pk, then=pos) for pos, pk in enumerate(fuzzy_ids, start=1)
        # ]

        # preserved_order = Case(
        #     *ordering_cases,
        #     output_field=IntegerField(),
        # )

        # # 4. Add deterministic tie-breakers ("name", "id") so pagination is 100% stable
        # combined_qs = (
        #     queryset.filter(id__in=all_ids)
        #     .order_by(preserved_order, "name", "id")
        # )        


class DonorSearchMixin(CommonSearchMixin):
    @classmethod
    def get_search_results(cls, queryset: QuerySet[Donor], query: str, language_code: str) -> QuerySet:
        # Split the input query items into a maximum of 3 words, so that we can search for first name, last name
        # and contact information separately without requiring fuzzy search
        query_items = query.strip().split(maxsplit=3) if query else []

        query_name_filter = Q()
        for item in query_items:
            query_name_filter &= Q(f_name__icontains=item) | Q(l_name__icontains=item)
        donors = queryset.filter(query_name_filter).all()

        query_contact_filter = Q()
        for item in query_items:
            query_contact_filter &= Q(email__icontains=item) | Q(phone__icontains=item)
        contact_donors = queryset.exclude(is_anonymous=True).filter(query_contact_filter).all()

        return donors | contact_donors
